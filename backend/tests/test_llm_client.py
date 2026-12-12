from __future__ import annotations

import asyncio
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from services.llm_client import (
    LLMClient,
    LLMConfigurationError,
    LLMRequestError,
    LLMSettings,
    record_agent_run_usage,
)


def settings(**overrides: object) -> LLMSettings:
    values: dict[str, object] = {
        "api_key": "test-key",
        "base_url": "https://openrouter.test/api/v1",
        "default_model": "provider/primary",
        "fallback_model": "provider/fallback",
        "retry_backoff_seconds": 0,
    }
    values.update(overrides)
    return LLMSettings(**values)  # type: ignore[arg-type]


def completion(model: str = "provider/primary") -> dict[str, object]:
    return {
        "model": model,
        "choices": [{"message": {"role": "assistant", "content": "Hello"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 4, "cost": "0.0012"},
    }


def test_complete_sends_chat_request_and_parses_usage_and_tool_calls() -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        payload = completion()
        payload["choices"] = [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{"id": "call-1", "type": "function"}],
                }
            }
        ]
        return httpx.Response(200, json=payload)

    client = LLMClient(
        settings(),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    result = asyncio.run(
        client.complete(
            task="agent",
            messages=[{"role": "user", "content": "question"}],
            tools=[{"type": "function", "function": {"name": "lookup"}}],
            tool_choice="auto",
        )
    )

    assert len(requests) == 1
    assert requests[0].url.path == "/api/v1/chat/completions"
    assert requests[0].headers["Authorization"] == "Bearer test-key"
    assert result.content is None
    assert result.tool_calls == [{"id": "call-1", "type": "function"}]
    assert result.model == "provider/primary"
    assert result.prompt_tokens == 10
    assert result.completion_tokens == 4
    assert result.cost == Decimal("0.0012")
    assert result.latency_ms >= 0


def test_complete_retries_transient_errors_then_uses_fallback() -> None:
    models: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        model = request.read().decode()
        models.append(
            "provider/fallback"
            if '"provider/fallback"' in model
            else "provider/primary"
        )
        if len(models) < 3:
            return httpx.Response(503, json={"error": "unavailable"})
        return httpx.Response(200, json=completion("provider/fallback"))

    client = LLMClient(
        settings(retries=1),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    result = asyncio.run(client.complete(task="draft", messages=[]))

    assert models == ["provider/primary", "provider/primary", "provider/fallback"]
    assert result.model == "provider/fallback"


def test_complete_uses_fallback_for_timeout_after_retries() -> None:
    models: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = request.read().decode()
        model = (
            "provider/fallback" if '"provider/fallback"' in body else "provider/primary"
        )
        models.append(model)
        if model == "provider/primary":
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(200, json=completion(model))

    client = LLMClient(
        settings(retries=2, column_mapping_model="provider/primary"),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    result = asyncio.run(client.complete(task="column_mapping", messages=[]))

    assert models == [
        "provider/primary",
        "provider/primary",
        "provider/primary",
        "provider/fallback",
    ]
    assert result.model == "provider/fallback"


def test_complete_raises_on_bad_response_without_retrying() -> None:
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"choices": []})

    client = LLMClient(
        settings(retries=0, fallback_model=None),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    with pytest.raises(LLMRequestError, match="invalid completion"):
        asyncio.run(client.complete(task="agent", messages=[]))
    assert calls == 1


def test_model_selection_and_run_usage_accumulation() -> None:
    configured = settings(
        agent_model="provider/strong",
        draft_model="provider/cheap",
        column_mapping_model="provider/column-map",
    )
    assert configured.model_for_task("agent") == "provider/strong"
    assert configured.model_for_task("draft") == "provider/cheap"
    assert configured.model_for_task("column_mapping") == "provider/column-map"
    with pytest.raises(ValueError, match="Unknown LLM task"):
        configured.model_for_task("unknown")

    run = SimpleNamespace(
        model=None,
        prompt_tokens=5,
        completion_tokens=2,
        cost_estimate=Decimal("0.0003"),
        latency_ms=11,
    )
    response = LLMClient._parse_response(
        completion("provider/fallback"),
        requested_model="provider/primary",
        latency_ms=23,
    )
    record_agent_run_usage(run, response)

    assert run.model == "provider/fallback"
    assert run.prompt_tokens == 15
    assert run.completion_tokens == 6
    assert run.cost_estimate == Decimal("0.0015")
    assert run.latency_ms == 34


def test_settings_require_key_and_validate_retry_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENROUTER_MODEL", "provider/model")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(LLMConfigurationError, match="OPENROUTER_API_KEY"):
        LLMSettings.from_env()

    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("LLM_RETRIES", "-1")
    with pytest.raises(LLMConfigurationError, match="cannot be negative"):
        LLMSettings.from_env()


def test_complete_omits_openrouter_usage_flag_for_non_openrouter_endpoints() -> None:
    captured: list[bytes] = []

    def respond(request: httpx.Request) -> httpx.Response:
        captured.append(request.read())
        return httpx.Response(200, json=completion("gemini-2.5-flash"))

    client = LLMClient(
        settings(
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            default_model="gemini-2.5-flash",
            fallback_model=None,
        ),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    result = asyncio.run(
        client.complete(
            task="agent",
            messages=[{"role": "user", "content": "hello"}],
        )
    )

    assert result.model == "gemini-2.5-flash"
    assert b'"usage"' not in captured[0]
