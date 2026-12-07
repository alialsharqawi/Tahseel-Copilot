from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace

import httpx
import pytest

from api.v1.imports import (
    _decode_mapping,
    _payment_target_mapping,
    _payment_response_mapping,
    _suggest_mapping,
)
from services.column_mapping import (
    MASK_UNKNOWN_HEADER,
    merge_mapping_suggestions,
    propose_column_mapping,
)
from services.data_import import suggest_mapping
from services.llm_client import (
    LLMClient,
    LLMConfigurationError,
    LLMRequestError,
    LLMSettings,
)


class FakeLLM:
    def __init__(self, content: str | None = None, error: Exception | None = None):
        self.content = content
        self.error = error
        self.request: dict[str, object] | None = None

    async def __aenter__(self) -> FakeLLM:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def complete(self, **kwargs: object) -> SimpleNamespace:
        self.request = kwargs
        if self.error is not None:
            raise self.error
        return SimpleNamespace(content=self.content)


def _user_payload(llm: FakeLLM) -> dict[str, object]:
    assert llm.request is not None
    messages = llm.request["messages"]
    assert isinstance(messages, list)
    user_message = next(message for message in messages if message["role"] == "user")
    return json.loads(user_message["content"])


def test_actual_llmclient_http_payload_contains_no_original_headers_or_values() -> None:
    headers = [
        "Customer: Jane Doe jane@example.test",
        "Invoice Ref ID-778812",
        "Invoice Amount Acme Holdings",
        "Invoice Date",
        "Debtor Phone",
        "Buyer Email",
        "private-token-009",
    ]
    rows = [
        {
            headers[0]: "Fatma Synthetic",
            headers[1]: "INV-REALISTIC-8891",
            headers[2]: "125000.50",
            headers[3]: "2026-11-01",
            headers[4]: "+1 202 555 0199",
            headers[5]: "buyer@example.test",
            headers[6]: "free-form identifying note",
        }
    ]
    captured: list[dict[str, object]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "provider/column-mapper",
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": '{"mapping":{"customer_name":"column_1"}}',
                        }
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    async def execute() -> dict[str, str]:
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        settings = LLMSettings(
            api_key="synthetic-test-key",
            base_url="https://openrouter.test/api/v1",
            default_model="provider/default",
            fallback_model=None,
            column_mapping_model="provider/column-mapper",
            retries=0,
        )
        try:
            async with LLMClient(settings, http_client=http_client) as llm:
                return await propose_column_mapping(
                    llm,
                    headers=headers,
                    rows=rows,
                    allowed_fields={
                        "customer_name",
                        "invoice_number",
                        "invoice_amount",
                    },
                )
        finally:
            await http_client.aclose()

    result = asyncio.run(execute())

    assert result == {"customer_name": headers[0]}
    assert len(captured) == 1
    actual_http_body = json.dumps(captured[0], ensure_ascii=True)
    for private_value in (
        *headers,
        "Jane Doe",
        "jane@example.test",
        "ID-778812",
        "Acme Holdings",
        "Fatma Synthetic",
        "INV-REALISTIC-8891",
        "125000.50",
        "2026-11-01",
        "+1 202 555 0199",
        "buyer@example.test",
        "free-form identifying note",
    ):
        assert private_value not in actual_http_body
    for masked_type in ("<TEXT>", "<NUMBER>", "<DATE>", "<PHONE>", "<EMAIL>"):
        assert masked_type in actual_http_body
    assert captured[0]["model"] == "provider/column-mapper"
    assert "column_1" in actual_http_body


@pytest.mark.parametrize(
    "content",
    [
        '{"mapping":{"customer_name":"source_header"}}',
        '{"mapping":{"customer_name":"column_9"}}',
        '{"mapping":{"unsupported_field":"column_1"}}',
        '{"mapping":{"customer_name":"column_1","invoice_number":"column_1"}}',
        '{"mapping":{"customer_name":"column_1","customer_name":"column_2"}}',
        "not-json",
        "",
    ],
)
def test_invalid_or_malformed_model_output_is_rejected(content: str) -> None:
    llm = FakeLLM(content)
    with pytest.raises((ValueError, json.JSONDecodeError)):
        asyncio.run(
            propose_column_mapping(
                llm,
                headers=["Client Name", "Invoice Ref"],
                rows=[{"Client Name": "Synthetic", "Invoice Ref": "INV-001"}],
                allowed_fields={"customer_name", "invoice_number"},
            )
        )


def test_ambiguous_headers_are_described_only_with_safe_terms() -> None:
    llm = FakeLLM('{"mapping":{}}')
    asyncio.run(
        propose_column_mapping(
            llm,
            headers=["Jane Doe 991-AB", "Customer email: jane@example.test"],
            rows=[{"Jane Doe 991-AB": "x", "Customer email: jane@example.test": "y"}],
            allowed_fields={"customer_name"},
        )
    )

    payload = json.dumps(llm.request, ensure_ascii=True)
    assert "Jane" not in payload
    assert "Doe" not in payload
    assert "991" not in payload
    assert "jane@example.test" not in payload
    assert MASK_UNKNOWN_HEADER in payload
    assert _user_payload(llm)["source_columns"] == [
        {"id": "column_1", "description": MASK_UNKNOWN_HEADER},
        {"id": "column_2", "description": "customer email"},
    ]


def test_camel_case_and_arabic_headers_have_only_safe_payload_descriptions() -> None:
    llm = FakeLLM('{"mapping":{}}')
    headers = [
        "invoiceDate",
        "اسم العميل",
        "InvoiceRef",
        "اسم العميل: أحمد حسن",
        "رمز سري 991",
    ]
    rows = [
        {
            "invoiceDate": "2026-11-01",
            "اسم العميل": "Synthetic",
            "InvoiceRef": "INV-001",
            "اسم العميل: أحمد حسن": "Private Name",
            "رمز سري 991": "secret",
        }
    ]

    asyncio.run(
        propose_column_mapping(
            llm,
            headers=headers,
            rows=rows,
            allowed_fields={"customer_name", "invoice_date", "invoice_number"},
        )
    )

    payload = json.dumps(llm.request, ensure_ascii=False)
    assert "invoiceDate" not in payload
    assert "InvoiceRef" not in payload
    assert "أحمد" not in payload
    assert "حسن" not in payload
    assert "رمز" not in payload
    assert "سري" not in payload
    assert "2026-11-01" not in payload
    assert _user_payload(llm)["source_columns"] == [
        {"id": "column_1", "description": "invoice date"},
        {"id": "column_2", "description": "اسم العميل"},
        {"id": "column_3", "description": "invoice ref"},
        {"id": "column_4", "description": "اسم العميل"},
        {"id": "column_5", "description": MASK_UNKNOWN_HEADER},
    ]


def test_provider_payload_rejects_wide_file_before_prompt_building() -> None:
    llm = FakeLLM('{"mapping":{}}')
    headers = [f"Extra Column {index}" for index in range(101)]

    with pytest.raises(ValueError, match="100-column limit"):
        asyncio.run(
            propose_column_mapping(
                llm,
                headers=headers,
                rows=[dict.fromkeys(headers, "private-value")],
                allowed_fields={"customer_name"},
            )
        )

    assert llm.request is None


def test_deterministic_aliases_win_and_conflicting_model_additions_are_skipped() -> (
    None
):
    headers = ["Client Name", "Debtor", "Invoice Date", "Invoice Ref"]
    deterministic = {
        "customer_name": "Client Name",
        "invoice_number": "Invoice Ref",
    }

    merged = merge_mapping_suggestions(
        deterministic,
        {
            "customer_name": "Debtor",
            "invoice_number": "Client Name",
            "invoice_date": "Invoice Date",
        },
        headers=headers,
        allowed_fields={"customer_name", "invoice_number", "invoice_date"},
    )

    assert merged == {
        "customer_name": "Client Name",
        "invoice_date": "Invoice Date",
        "invoice_number": "Invoice Ref",
    }
    assert len(merged.values()) == len(set(merged.values()))


def test_payment_amount_target_is_resolved_without_losing_the_model_mapping() -> None:
    aliases = {
        "invoice_number": "Invoice Ref",
        "payment_date": "Received",
        "invoice_amount": "Paid Amount",
    }
    canonical = _payment_target_mapping(aliases)
    assert canonical == {
        "invoice_number": "Invoice Ref",
        "payment_date": "Received",
        "amount": "Paid Amount",
    }
    assert _payment_response_mapping(aliases, canonical) == {
        "invoice_number": "Invoice Ref",
        "payment_date": "Received",
        "amount": "Paid Amount",
    }


def test_deterministic_payment_amount_alias_wins_over_model_amount() -> None:
    merged = merge_mapping_suggestions(
        {"amount": "Amount"},
        {"amount": "Cash In"},
        headers=["Amount", "Cash In"],
        allowed_fields={"amount"},
    )

    assert merged == {"amount": "Amount"}


def test_model_only_payment_amount_is_returned_as_canonical_amount() -> None:
    assert _payment_response_mapping(
        {"invoice_number": "Reference"},
        {
            "invoice_number": "Reference",
            "payment_date": "Received",
            "amount": "Cash In",
        },
    ) == {
        "invoice_number": "Reference",
        "payment_date": "Received",
        "amount": "Cash In",
    }


def test_column_mapping_never_uses_default_model_without_task_override() -> None:
    settings = LLMSettings(
        api_key="synthetic-key",
        base_url="https://openrouter.test",
        default_model="provider/default",
        fallback_model=None,
        column_mapping_model=None,
    )

    with pytest.raises(
        LLMConfigurationError,
        match="OPENROUTER_MODEL_COLUMN_MAPPING",
    ):
        settings.model_for_task("column_mapping")


def test_user_mapping_json_rejects_duplicate_target_keys() -> None:
    with pytest.raises(ValueError, match="duplicate target fields"):
        _decode_mapping(
            '{"customer_name":"Client","customer_name":"Other"}',
            "Mapping",
        )


@pytest.mark.parametrize(
    "failure",
    [
        LLMConfigurationError("missing configuration"),
        LLMRequestError("provider timeout"),
        LLMRequestError("provider request failed"),
    ],
)
def test_llm_failures_fall_back_to_deterministic_aliases(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: Exception,
) -> None:
    caplog.set_level(logging.WARNING, logger="api.v1.imports")
    headers = ["Client Name", "Invoice Ref"]
    deterministic = suggest_mapping(headers)
    llm = FakeLLM(error=failure)
    monkeypatch.setattr("api.v1.imports.LLMClient", lambda: llm)

    result = asyncio.run(
        _suggest_mapping(
            headers=headers,
            rows=[{"Client Name": "Synthetic Customer", "Invoice Ref": "INV-TEST"}],
            deterministic=deterministic,
            allowed_fields={"customer_name", "invoice_number"},
        )
    )

    assert result == deterministic
    assert "using deterministic aliases" in caplog.text
    assert "Synthetic Customer" not in caplog.text
    assert "INV-TEST" not in caplog.text


def test_missing_llm_configuration_falls_back_to_deterministic_aliases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = ["Client Name", "Invoice Ref"]
    deterministic = suggest_mapping(headers)

    def missing_configuration() -> FakeLLM:
        raise LLMConfigurationError("missing configuration")

    monkeypatch.setattr("api.v1.imports.LLMClient", missing_configuration)
    result = asyncio.run(
        _suggest_mapping(
            headers=headers,
            rows=[],
            deterministic=deterministic,
            allowed_fields={"customer_name", "invoice_number"},
        )
    )

    assert result == deterministic


def test_complete_required_deterministic_mapping_makes_zero_provider_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class UnexpectedLLM:
        async def __aenter__(self) -> UnexpectedLLM:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def complete(self, **kwargs: object) -> None:
            raise AssertionError("Provider call was not expected.")

    monkeypatch.setattr("api.v1.imports.LLMClient", UnexpectedLLM)
    headers = [
        "Client",
        "Invoice Number",
        "Invoice Date",
        "Due Date",
        "Invoice Amount",
    ]
    deterministic = suggest_mapping(headers)

    result = asyncio.run(
        _suggest_mapping(
            headers=headers,
            rows=[],
            deterministic=deterministic,
            allowed_fields=set(
                {
                    "customer_name",
                    "invoice_number",
                    "invoice_date",
                    "due_date",
                    "invoice_amount",
                }
            ),
            required_fields=frozenset(
                {
                    "customer_name",
                    "invoice_number",
                    "invoice_date",
                    "due_date",
                    "invoice_amount",
                }
            ),
        )
    )

    assert result == deterministic


def test_fallback_logs_never_include_uploaded_headers_or_values(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING, logger="api.v1.imports")
    header = "Customer Jane Example jane@example.test"
    value = "Synthetic Customer INV-PRIVATE-9081"
    monkeypatch.setattr("api.v1.imports.LLMClient", lambda: FakeLLM(content="not-json"))

    result = asyncio.run(
        _suggest_mapping(
            headers=[header],
            rows=[{header: value}],
            deterministic={},
            allowed_fields={"customer_name"},
        )
    )

    assert result == {}
    assert header not in caplog.text
    assert value not in caplog.text
    assert "jane@example.test" not in caplog.text


@pytest.mark.parametrize(
    "content",
    [
        "not-json",
        "",
        '{"mapping":{"customer_name":"column_99"}}',
    ],
)
def test_invalid_llm_responses_fall_back_to_deterministic_aliases(
    monkeypatch: pytest.MonkeyPatch,
    content: str,
) -> None:
    headers = ["Client Name", "Invoice Ref"]
    deterministic = suggest_mapping(headers)
    monkeypatch.setattr("api.v1.imports.LLMClient", lambda: FakeLLM(content=content))

    result = asyncio.run(
        _suggest_mapping(
            headers=headers,
            rows=[{"Client Name": "Synthetic Customer", "Invoice Ref": "INV-TEST"}],
            deterministic=deterministic,
            allowed_fields={"customer_name", "invoice_number"},
        )
    )

    assert result == deterministic
