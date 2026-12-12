from __future__ import annotations

import asyncio
import json
import os
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

import httpx

if TYPE_CHECKING:
    from db.models import AgentRun


class LLMConfigurationError(RuntimeError):
    """Raised when the OpenRouter client is not configured correctly."""


class LLMRequestError(RuntimeError):
    """Raised when OpenRouter and the configured fallback both fail."""


@dataclass(frozen=True)
class LLMSettings:
    api_key: str
    base_url: str
    default_model: str
    fallback_model: str | None
    agent_model: str | None = None
    draft_model: str | None = None
    column_mapping_model: str | None = None
    timeout_seconds: float = 30.0
    retries: int = 2
    retry_backoff_seconds: float = 0.25

    @classmethod
    def from_env(cls) -> LLMSettings:
        """Load OpenRouter settings without requiring a key at import time."""
        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        default_model = os.getenv("OPENROUTER_MODEL", "").strip()
        if not api_key:
            raise LLMConfigurationError("OPENROUTER_API_KEY must be set.")
        if not default_model:
            raise LLMConfigurationError("OPENROUTER_MODEL must be set.")
        try:
            timeout_seconds = float(os.getenv("LLM_TIMEOUT_SECONDS", "30"))
            retries = int(os.getenv("LLM_RETRIES", "2"))
            retry_backoff_seconds = float(
                os.getenv("LLM_RETRY_BACKOFF_SECONDS", "0.25")
            )
        except ValueError as exc:
            raise LLMConfigurationError(
                "LLM timeout, retry, and backoff settings must be numeric."
            ) from exc
        if timeout_seconds <= 0:
            raise LLMConfigurationError(
                "LLM_TIMEOUT_SECONDS must be greater than zero."
            )
        if retries < 0:
            raise LLMConfigurationError("LLM_RETRIES cannot be negative.")
        if retry_backoff_seconds < 0:
            raise LLMConfigurationError("LLM_RETRY_BACKOFF_SECONDS cannot be negative.")

        return cls(
            api_key=api_key,
            base_url=(
                os.getenv("OPENROUTER_BASE_URL", "").strip()
                or "https://openrouter.ai/api/v1"
            ).rstrip("/"),
            default_model=default_model,
            fallback_model=os.getenv("OPENROUTER_FALLBACK_MODEL", "").strip() or None,
            agent_model=os.getenv("OPENROUTER_MODEL_AGENT", "").strip() or None,
            draft_model=os.getenv("OPENROUTER_MODEL_DRAFT", "").strip() or None,
            column_mapping_model=os.getenv(
                "OPENROUTER_MODEL_COLUMN_MAPPING", ""
            ).strip()
            or None,
            timeout_seconds=timeout_seconds,
            retries=retries,
            retry_backoff_seconds=retry_backoff_seconds,
        )

    def model_for_task(self, task: str) -> str:
        """Select a configured model for a known product task."""
        overrides = {
            "agent": self.agent_model,
            "draft": self.draft_model,
            "column_mapping": self.column_mapping_model,
        }
        if task not in overrides:
            raise ValueError(f"Unknown LLM task: {task}")
        if task == "column_mapping" and self.column_mapping_model is None:
            raise LLMConfigurationError(
                "OPENROUTER_MODEL_COLUMN_MAPPING must be set to enable column mapping."
            )
        return overrides[task] or self.default_model


@dataclass(frozen=True)
class LLMResponse:
    """OpenAI-compatible chat result and metering data for one model call."""

    model: str
    message: dict[str, Any]
    prompt_tokens: int | None
    completion_tokens: int | None
    cost: Decimal | None
    latency_ms: int

    @property
    def content(self) -> str | None:
        content = self.message.get("content")
        return content if isinstance(content, str) else None

    @property
    def tool_calls(self) -> list[dict[str, Any]]:
        tool_calls = self.message.get("tool_calls", [])
        return tool_calls if isinstance(tool_calls, list) else []


class LLMClient:
    """Shared async OpenRouter client for text, structured, and tool calls."""

    def __init__(
        self,
        settings: LLMSettings | None = None,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings or LLMSettings.from_env()
        self._http_client = http_client or httpx.AsyncClient()
        self._owns_http_client = http_client is None

    async def aclose(self) -> None:
        if self._owns_http_client:
            await self._http_client.aclose()

    async def __aenter__(self) -> LLMClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def complete(
        self,
        *,
        task: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        **options: Any,
    ) -> LLMResponse:
        """Request a chat completion, retrying then trying the fallback model."""
        model = self.settings.model_for_task(task)
        models = [model]
        fallback = self.settings.fallback_model
        if fallback and fallback != model:
            models.append(fallback)

        started = time.perf_counter()
        errors: list[Exception] = []
        for candidate in models:
            for attempt in range(self.settings.retries + 1):
                payload: dict[str, Any] = {
                    "model": candidate,
                    "messages": messages,
                    **options,
                }
                if "openrouter" in self.settings.base_url.lower():
                    payload["usage"] = {"include": True}
                if tools is not None:
                    payload["tools"] = tools
                else:
                    payload.pop("tool_choice", None)
                try:
                    response = await self._http_client.post(
                        f"{self.settings.base_url}/chat/completions",
                        headers={
                            "Authorization": f"Bearer {self.settings.api_key}",
                            "Content-Type": "application/json",
                        },
                        json=payload,
                        timeout=self.settings.timeout_seconds,
                    )
                    response.raise_for_status()
                    body = response.json()
                except httpx.HTTPStatusError as exc:
                    errors.append(exc)
                    if not self._is_retryable_status(exc.response.status_code):
                        break
                except (
                    httpx.TimeoutException,
                    httpx.TransportError,
                    json.JSONDecodeError,
                    ValueError,
                ) as exc:
                    errors.append(exc)
                else:
                    return self._parse_response(
                        body,
                        requested_model=candidate,
                        latency_ms=round((time.perf_counter() - started) * 1000),
                    )
                if attempt < self.settings.retries:
                    delay = self.settings.retry_backoff_seconds * (2**attempt)
                    if delay:
                        await asyncio.sleep(delay)

        raise LLMRequestError(
            f"OpenRouter request failed for {len(models)} configured model(s)."
        ) from (errors[-1] if errors else None)

    @staticmethod
    def _is_retryable_status(status_code: int) -> bool:
        return status_code in {408, 429} or status_code >= 500

    @staticmethod
    def _parse_response(
        payload: Any, *, requested_model: str, latency_ms: int
    ) -> LLMResponse:
        try:
            choice = payload["choices"][0]
            message = choice["message"]
            if not isinstance(message, dict):
                raise TypeError
            usage = payload.get("usage") or {}
            model = payload.get("model") or requested_model
            prompt_tokens = usage.get("prompt_tokens")
            completion_tokens = usage.get("completion_tokens")
            raw_cost = usage.get("cost")
            cost = Decimal(str(raw_cost)) if raw_cost is not None else None
        except (KeyError, IndexError, TypeError, InvalidOperation, ValueError) as exc:
            raise LLMRequestError(
                "OpenRouter returned an invalid completion response."
            ) from exc
        if not isinstance(model, str):
            raise LLMRequestError("OpenRouter returned an invalid model identifier.")
        return LLMResponse(
            model=model,
            message=message,
            prompt_tokens=prompt_tokens if isinstance(prompt_tokens, int) else None,
            completion_tokens=(
                completion_tokens if isinstance(completion_tokens, int) else None
            ),
            cost=cost,
            latency_ms=latency_ms,
        )


def record_agent_run_usage(agent_run: AgentRun, response: LLMResponse) -> None:
    """Accumulate one completion's metering fields on its pending AgentRun row."""
    agent_run.model = response.model
    if response.prompt_tokens is not None:
        agent_run.prompt_tokens = (
            agent_run.prompt_tokens or 0
        ) + response.prompt_tokens
    if response.completion_tokens is not None:
        agent_run.completion_tokens = (
            agent_run.completion_tokens or 0
        ) + response.completion_tokens
    if response.cost is not None:
        agent_run.cost_estimate = (
            agent_run.cost_estimate or Decimal("0")
        ) + response.cost
    agent_run.latency_ms = (agent_run.latency_ms or 0) + response.latency_ms
