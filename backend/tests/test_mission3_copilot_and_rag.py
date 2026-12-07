from __future__ import annotations

import asyncio
import json
import math
from collections.abc import Iterator
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from api.v1 import agent_tools as agent_tools_api
from auth.dependencies import (
    AuthenticatedUser,
)
from auth.permissions import Role
from db.models import (
    AuditLog,
    CustomerNote,
    Document,
    DocumentChunk,
    Invoice,
    Payment,
    PolicyRule,
)
from db.session import get_db
from main import app
from services import recommendations as recommendations_service
from services.agent_orchestrator import (
    MAX_TOOL_INVOCATIONS,
    SAFE_NUMERIC_FALLBACK_AR,
    STATUS_COMPLETED,
    STATUS_TOOL_LIMIT_EXCEEDED,
    STATUS_UNVERIFIED_NUMBERS,
    TOOL_LIMIT_MESSAGE_AR,
    run_agent,
)
from services.column_mapping import _mask_value, _parse_mapping
from services.domain_tools import MAX_TOOL_OUTPUT_ROWS, register_domain_tools
from services.draft_generator import generate_customer_draft
from services.embeddings import (
    EMBEDDING_DIMENSION,
    MultilingualEmbeddingService,
    get_embedding_service,
)
from services.llm_client import (
    LLMClient,
    LLMConfigurationError,
    LLMRequestError,
    LLMResponse,
    LLMSettings,
)
from services.memory_tool import register_memory_tool
from services.number_check import (
    KIND_IDENTIFIER,
    KIND_NUMBER,
    extract_numbers,
    post_check,
    provenance_from_result,
)
from services.policy_documents import (
    PolicyPassage,
    chunk_policy_passages,
    parse_policy_document,
)
from services.policy_retrieval import (
    PolicyCitation,
    PolicyRetrievalResult,
    TriggeredPolicyRule,
    retrieve_policy,
    retrieve_policy_with_conflict_check,
)
from services.tool_registry import Tool, ToolContext, ToolRegistry
from sqlalchemy.sql.elements import (
    BinaryExpression,
    BooleanClauseList,
    False_,
    Grouping,
    True_,
)

from tests.test_auth_and_roles import (
    InMemorySession,
    _login_headers,
    _seed_two_tenants,
)


class _VectorInMemorySession(InMemorySession):
    """InMemorySession with support for OR Grouping, <=, not_in, and True_/False_."""

    def _eval_expr(self, expr, row):
        if isinstance(expr, Grouping):
            return self._eval_expr(expr.element, row)
        if isinstance(expr, True_):
            return True
        if isinstance(expr, False_):
            return False
        if isinstance(expr, BooleanClauseList):
            results = [bool(self._eval_expr(clause, row)) for clause in expr.clauses]
            if expr.operator.__name__ == "and_":
                return all(results)
            if expr.operator.__name__ == "or_":
                return any(results)
        if isinstance(expr, BinaryExpression):
            left = self._eval_expr(expr.left, row)
            right = self._eval_expr(expr.right, row)
            op_name = getattr(expr.operator, "__name__", "")
            if op_name == "not_in_op":
                return left not in right
            if op_name == "le":
                return left is not None and right is not None and left <= right
            if op_name == "lt":
                return left is not None and right is not None and left < right
            if op_name == "ge":
                return left is not None and right is not None and left >= right
            if op_name == "gt":
                return left is not None and right is not None and left > right
        return super()._eval_expr(expr, row)


REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_DIR = REPO_ROOT / "data" / "policies"


# ---------- 1. Policy chunking & long note embeddings ----------


def test_all_20_policies_emit_zero_junk_chunks_and_preserve_hierarchy_and_conflicts() -> (
    None
):
    policy_files = sorted(POLICY_DIR.glob("SD-*.md"))
    assert len(policy_files) == 20

    total_chunks = 0
    sd002_passages: list[PolicyPassage] = []
    for path in policy_files:
        passages = parse_policy_document(path.name, path.read_bytes())
        assert len(passages) == 2, path.name
        for passage in passages:
            assert passage.text.strip() not in {"English", "العربية"}
            assert len(passage.text.strip()) > 30
            assert passage.section is not None
            assert path.name[:6] in passage.section
            assert "(English)" in passage.section or "(العربية)" in passage.section
        if path.name.startswith("SD-002"):
            sd002_passages = passages
        total_chunks += len(passages)

    assert total_chunks == 40
    assert any("deliberately conflicts with SD-003" in p.text for p in sd002_passages)


def test_sentence_boundary_preserves_abbreviations_currencies_and_list_numbers() -> (
    None
):
    text = (
        "1. Payment is due in ج.م. 5000 only. "
        "Use e.g. bank transfer for L.E. 5000. Confirm receipt."
    )
    chunks = chunk_policy_passages(
        [PolicyPassage(text, "§1.1")],
        token_count=lambda value: len(value.split()),
        max_tokens=10,
        overlap_tokens=0,
    )
    assert any("ج.م. 5000" in chunk.text for chunk in chunks)
    assert any("e.g. bank transfer" in chunk.text for chunk in chunks)
    assert chunks[0].text.startswith("1. Payment")


def test_chunk_policy_passages_avoids_quadratic_tokenization() -> None:
    calls = 0

    def counting_tokenizer(value: str) -> int:
        nonlocal calls
        calls += 1
        return len(value.split())

    words = [f"word{i}" for i in range(700)]
    chunks = chunk_policy_passages(
        [PolicyPassage(" ".join(words), "§1")],
        token_count=counting_tokenizer,
        max_tokens=100,
        overlap_tokens=10,
    )
    assert len(chunks) >= 7
    assert all(len(c.text.split()) <= 100 for c in chunks)
    # Linear + O(log K) per chunk stays well under ~1,000 calls (vs ~35,000+ quadratic).
    assert calls < 1000


def test_long_note_over_512_tokens_is_chunked_mean_pooled_and_l2_normalized() -> None:
    class DirectionalEncoder:
        def __init__(self) -> None:
            self.calls: list[list[str]] = []
            self.tokenizer = SimpleNamespace(encode=lambda text, **_: text.split())

        def encode(self, sentences: list[str], **_kwargs: object) -> list[list[float]]:
            self.calls.append(sentences)
            vectors: list[list[float]] = []
            for sentence in sentences:
                vec = [0.0] * EMBEDDING_DIMENSION
                if "TRAILING_AGREEMENT_MARKER" in sentence:
                    vec[1] = 1.0
                else:
                    vec[0] = 1.0
                vectors.append(vec)
            return vectors

    encoder = DirectionalEncoder()
    service = MultilingualEmbeddingService(encoder)  # type: ignore[arg-type]
    long_note = " ".join(["padding"] * 650 + ["TRAILING_AGREEMENT_MARKER"])

    result = service.embed_passages([long_note])
    assert len(result) == 1
    vec = result[0]
    assert len(vec) == EMBEDDING_DIMENSION
    # Trailing chunk contributed to the mean-pooled embedding and norm is L2-normalized.
    assert vec[0] > 0
    assert vec[1] > 0
    norm = math.sqrt(sum(v * v for v in vec))
    assert math.isclose(norm, 1.0, rel_tol=1e-6)
    assert len(encoder.calls[0]) >= 2


# ---------- 2. Policy retrieval filters, ledger context, conflict check, tool ----------


def test_policy_retrieval_filters_customer_id_effective_date_and_evaluates_limit_rule() -> (
    None
):
    tenant_id = uuid4()
    cust_a = uuid4()
    cust_b = uuid4()
    doc_general = SimpleNamespace(id=uuid4(), name="General Policy")
    doc_future = SimpleNamespace(id=uuid4(), name="Future Policy")
    doc_cust_a = SimpleNamespace(id=uuid4(), name="Customer A Contract")
    doc_cust_b = SimpleNamespace(id=uuid4(), name="Customer B Contract")
    unit_vec = [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)

    chunks = [
        SimpleNamespace(
            document_id=doc_general.id,
            customer_id=None,
            effective_date=date(2026, 1, 1),
            section="§1",
            page=None,
            text="General policy text",
            embedding=unit_vec,
        ),
        SimpleNamespace(
            document_id=doc_future.id,
            customer_id=None,
            effective_date=date(2027, 1, 1),
            section="§2",
            page=None,
            text="Future policy text",
            embedding=unit_vec,
        ),
        SimpleNamespace(
            document_id=doc_cust_a.id,
            customer_id=cust_a,
            effective_date=date(2026, 1, 1),
            section="§3",
            page=None,
            text="Customer A special terms",
            embedding=unit_vec,
        ),
        SimpleNamespace(
            document_id=doc_cust_b.id,
            customer_id=cust_b,
            effective_date=date(2026, 1, 1),
            section="§4",
            page=None,
            text="Customer B confidential terms",
            embedding=unit_vec,
        ),
    ]
    inv_id = uuid4()
    # Stale paid_amount=999999 must be ignored; real ledger payment is only 20,000
    # leaving 60,000 overdue (above the 50,000 limit rule!).
    invoice = SimpleNamespace(
        id=inv_id,
        customer_id=cust_a,
        invoice_number="INV-LIMIT-1",
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 1, 31),
        amount=Decimal("80000.00"),
        paid_amount=Decimal("999999.00"),
        status="open",
    )
    payment = SimpleNamespace(
        id=uuid4(),
        customer_id=cust_a,
        invoice_id=inv_id,
        amount=Decimal("20000.00"),
        payment_date=date(2026, 2, 10),
    )
    limit_rule = SimpleNamespace(
        id=uuid4(),
        name="50k Overdue Limit",
        rule_type="limit",
        condition={
            "customer_id": {"eq": str(cust_a)},
            "overdue_amount": {"gt": 50000},
        },
        outcome={"requires_manager_review": True},
        source_document_id=doc_general.id,
        source_section="§14.1",
        active=True,
    )

    class StubAccess:
        def search_vectors(self, _model, _emb, *extra_conditions, limit):
            assert len(extra_conditions) == 2
            return chunks[:limit]

        def get(self, model, record_id):
            if model is Document:
                return {
                    d.id: d for d in (doc_general, doc_future, doc_cust_a, doc_cust_b)
                }.get(record_id)
            if getattr(model, "__name__", "") == "Customer" and record_id == cust_a:
                return SimpleNamespace(id=cust_a, tenant_id=tenant_id, tier="regular")
            return None

        def list(self, model, *_conditions, **_kwargs):
            if model is Invoice:
                return [invoice]
            if model is Payment:
                return [payment]
            if model is PolicyRule:
                return [limit_rule]
            return []

    embeddings = SimpleNamespace(embed_query=lambda _q: unit_vec)
    res_general = retrieve_policy(
        "terms",
        StubAccess(),  # type: ignore[arg-type]
        embeddings,  # type: ignore[arg-type]
        customer_id=None,
        as_of=date(2026, 3, 1),
    )
    assert [p.document for p in res_general.passages] == ["General Policy"]

    res_a = retrieve_policy(
        "terms",
        StubAccess(),  # type: ignore[arg-type]
        embeddings,  # type: ignore[arg-type]
        customer_id=cust_a,
        as_of=date(2026, 3, 1),
    )
    assert [p.document for p in res_a.passages] == [
        "General Policy",
        "Customer A Contract",
    ]
    assert [r.name for r in res_a.triggered_rules] == ["50k Overdue Limit"]


def test_conflict_check_strips_code_fences_and_accepts_three_way_conflicts() -> None:
    unit_vec = [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)
    docs = [SimpleNamespace(id=uuid4(), name=f"Policy {i}") for i in range(3)]
    chunks = [
        SimpleNamespace(
            document_id=doc.id,
            customer_id=None,
            effective_date=date(2026, 1, 1),
            section=f"§{i}",
            page=None,
            text=f"Escalation threshold is {(i + 1) * 15} days.",
            embedding=unit_vec,
        )
        for i, doc in enumerate(docs)
    ]

    class StubAccess:
        def search_vectors(self, _model, _emb, *_conds, limit):
            return chunks[:limit]

        def get(self, model, record_id):
            return {d.id: d for d in docs}.get(record_id) if model is Document else None

        def list(self, *_args, **_kwargs):
            return []

    class FencedLLM:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def complete(self, **kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(
                content='```json\n{"conflicts":[{"passage_indices":[0,1,2]}]}\n```',
                model="synthetic/model",
                prompt_tokens=10,
                completion_tokens=5,
                cost=Decimal("0.001"),
                latency_ms=5,
            )

    llm = FencedLLM()
    run = SimpleNamespace(
        model=None,
        prompt_tokens=None,
        completion_tokens=None,
        cost_estimate=None,
        latency_ms=None,
    )
    result = asyncio.run(
        retrieve_policy_with_conflict_check(
            "escalation",
            StubAccess(),  # type: ignore[arg-type]
            SimpleNamespace(embed_query=lambda _q: unit_vec),  # type: ignore[arg-type]
            llm,  # type: ignore[arg-type]
            run,  # type: ignore[arg-type]
            as_of=date(2026, 6, 1),
        )
    )
    assert result.requires_human_review is True
    assert {c.document for c in result.conflict_citations} == {
        "Policy 0",
        "Policy 1",
        "Policy 2",
    }
    assert "suppress warnings" in llm.calls[0]["messages"][0]["content"]


# ---------- 3. GET /api/v1/documents ----------


def test_list_documents_endpoint_rbac_and_batch_chunk_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "APP_SECRET_KEY", "test-secret-with-at-least-thirty-two-bytes-1234"
    )
    fake_db = _VectorInMemorySession()
    data = _seed_two_tenants(fake_db)
    doc_a = Document(
        tenant_id=data["tenant_a"].id,
        name="SD-001.md",
        type="credit_policy",
        storage_path="a/sd-001.md",
        uploaded_by=data["owner_a"].id,
        effective_date=date(2026, 1, 1),
    )
    doc_b = Document(
        tenant_id=data["tenant_b"].id,
        name="SD-OTHER.md",
        type="credit_policy",
        storage_path="b/sd-other.md",
        uploaded_by=data["owner_b"].id,
        effective_date=date(2026, 1, 1),
    )
    fake_db.add(doc_a)
    fake_db.add(doc_b)
    fake_db.flush()
    for idx in range(3):
        fake_db.add(
            DocumentChunk(
                tenant_id=data["tenant_a"].id,
                document_id=doc_a.id,
                policy_type="credit_policy",
                section=f"§1.{idx}",
                text=f"chunk {idx}",
            )
        )
    fake_db.flush()

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            owner_headers = _login_headers(
                client, "owner.a@example.synthetic", "OwnerPass123!"
            )
            manager_headers = _login_headers(
                client, "manager.a@example.synthetic", "ManagerPass123!"
            )
            collector_headers = _login_headers(
                client, "collector.a1@example.synthetic", "CollectorPass123!"
            )

            assert (
                client.get("/api/v1/documents", headers=collector_headers).status_code
                == 403
            )
            res_owner = client.get("/api/v1/documents", headers=owner_headers)
            assert res_owner.status_code == 200, res_owner.text
            items = res_owner.json()
            assert len(items) == 1
            assert items[0]["name"] == "SD-001.md"
            assert items[0]["chunk_count"] == 3
            assert items[0]["created_at"] is not None

            res_manager = client.get("/api/v1/documents", headers=manager_headers)
            assert res_manager.status_code == 200
            assert len(res_manager.json()) == 1
    finally:
        app.dependency_overrides.clear()


# ---------- 4. FR-19 number_check, domain_tools, tool_registry, LLMClient ----------


def test_number_check_eliminates_prose_false_positives_and_supports_egp_and_arabic_units() -> (
    None
):
    prov = provenance_from_result(
        tool_call_id="c1",
        tool_name="get_receivables",
        output={
            "score": 75,
            "total_outstanding": "5000.00",
            "large_balance": "1250000.00",
            "days_overdue": 15,
            "forecasted_invoice_keys": [["CUS-1", "1001"]],
        },
        output_schema={
            "type": "object",
            "properties": {
                "score": {"type": "integer"},
                "total_outstanding": {"type": "string", "unit": "EGP"},
                "large_balance": {"type": "string", "unit": "EGP"},
                "days_overdue": {"type": "integer", "unit": "days"},
                "forecasted_invoice_keys": {
                    "type": "array",
                    "items": {
                        "type": "array",
                        "items": {"type": "string", "format": "identifier"},
                    },
                },
            },
        },
    )
    # Everyday prose words do NOT cause false positives.
    assert post_check("The customer risk score is 75.", prov).passed
    assert post_check("يرجى التواصل مع أحد ممثلينا، ألف شكر.", prov).passed
    assert post_check("راجع نص السياسة المعتمدة.", prov).passed
    # Prefix & suffix currency units, L.E. before L, and Egyptian Arabic variants.
    assert post_check("Balance is EGP 5,000.", prov).passed
    assert post_check("Balance is L.E. 5,000 and 5,000 L.E.", prov).passed
    assert post_check("الرصيد ج.م. 5,000 أو 5,000 جنية أو 5,000 جنيهات.", prov).passed
    assert post_check("التأخر 15 يومًا أو 15 يوما أو 15 ايام.", prov).passed
    assert post_check("Total is 1,250,000.00 EGP.", prov).passed
    # Genuine numeric words still fail closed.
    assert not post_check("ألف جنيه مستحقة.", prov).passed
    assert not post_check("There are three overdue invoices.", prov).passed
    # forecasted_invoice_keys never leaks numeric ID "1001" into KIND_NUMBER.
    assert any(p.kind == KIND_IDENTIFIER and p.normalized == "1001" for p in prov)
    assert not post_check("There are 1001 invoices.", prov).passed
    # L.E. does not match liters ("l").
    le_extracted = extract_numbers("5000 L.E.")
    assert le_extracted == [("5000", KIND_NUMBER, "egp", "5000")]


def test_tool_registry_filters_openai_specs_by_user_permission() -> None:
    registry = ToolRegistry()
    register_domain_tools(registry)
    collector = AuthenticatedUser(
        id=uuid4(),
        tenant_id=uuid4(),
        name="Collector",
        email="c@example.test",
        role=Role.COLLECTOR,
    )
    owner = AuthenticatedUser(
        id=uuid4(),
        tenant_id=collector.tenant_id,
        name="Owner",
        email="o@example.test",
        role=Role.OWNER,
    )
    collector_names = {
        s["function"]["name"] for s in registry.openai_specs(user=collector)
    }
    owner_names = {s["function"]["name"] for s in registry.openai_specs(user=owner)}
    assert "get_portfolio_kpis" not in collector_names
    assert "forecast_cash" not in collector_names
    assert "get_receivables" in collector_names
    assert {"get_portfolio_kpis", "forecast_cash"} <= owner_names


def test_domain_tools_history_filters_payments_before_slicing_and_uses_2_day_grace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import services.domain_tools as domain_tools

    tenant_id = uuid4()
    customer_id = uuid4()
    eligible_inv_id = uuid4()
    other_inv_id = uuid4()
    report_date = date(2026, 12, 5)

    eligible_invoice = SimpleNamespace(
        id=eligible_inv_id,
        customer_id=customer_id,
        invoice_number="INV-ELIGIBLE",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 11, 15),
        amount=Decimal("500.00"),
        status="open",
    )
    # 105 payments on an ineligible future invoice followed by 1 eligible payment.
    payments = [
        SimpleNamespace(
            id=uuid4(),
            customer_id=customer_id,
            invoice_id=other_inv_id,
            amount=Decimal("10.00"),
            payment_date=date(2026, 12, 4),
            method="bank",
        )
        for _ in range(MAX_TOOL_OUTPUT_ROWS + 5)
    ] + [
        SimpleNamespace(
            id=uuid4(),
            customer_id=customer_id,
            invoice_id=eligible_inv_id,
            amount=Decimal("100.00"),
            payment_date=date(2026, 11, 20),
            method="bank",
        )
    ]
    promise = SimpleNamespace(
        id=uuid4(),
        customer_id=customer_id,
        invoice_id=eligible_inv_id,
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 18),
        status="pending",
        source="ui",
        recorded_by=uuid4(),
        created_at=datetime(2026, 11, 17, tzinfo=timezone.utc),
    )

    access = SimpleNamespace(
        tenant_id=tenant_id,
        get=lambda *_args, **_kwargs: None,
        list=lambda model, *_args, **_kwargs: {
            Invoice: [eligible_invoice],
            Payment: payments,
            domain_tools.PromiseToPay: [promise],
            CustomerNote: [],
        }.get(model, []),
    )
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(id=customer_id, tier="regular", sales_rep=None),
    )
    monkeypatch.setattr(
        domain_tools,
        "_load_customer_inputs",
        lambda *_args: (
            [
                domain_tools.InvoiceInput(
                    customer_id=str(customer_id),
                    invoice_number="INV-ELIGIBLE",
                    invoice_date=date(2026, 11, 1),
                    due_date=date(2026, 11, 15),
                    amount=Decimal("500.00"),
                    status="open",
                )
            ],
            [
                domain_tools.PaymentInput(
                    customer_id=str(customer_id),
                    invoice_number="INV-ELIGIBLE",
                    payment_date=date(2026, 11, 20),
                    amount=Decimal("100.00"),
                )
            ],
        ),
    )
    registry = ToolRegistry()
    register_domain_tools(registry)
    ctx = ToolContext(
        access=access,  # type: ignore[arg-type]
        user=SimpleNamespace(id=uuid4(), tenant_id=tenant_id, role=Role.OWNER),  # type: ignore[arg-type]
        agent_run_id=uuid4(),
    )
    outcome = asyncio.run(
        registry.dispatch(
            "get_customer_history",
            {"customer_id": str(customer_id), "report_date": report_date.isoformat()},
            ctx,
            tool_call_id="hist-1",
        )
    )
    assert outcome.success is True
    # Eligible payment was NOT dropped by premature slicing before filtering!
    assert len(outcome.result["payments"]) == 1
    assert outcome.result["payments"][0]["amount"] == "100.00"
    # With default 2-day grace (11/18 + 2 = 11/20), payment on 11/20 keeps the promise!
    assert outcome.result["promises"][0]["status"] == "kept"


def test_llm_client_handles_malformed_json_200_with_retry_and_fallback() -> None:
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = request.read().decode()
        if '"provider/fallback"' in body:
            return httpx.Response(
                200,
                json={
                    "model": "provider/fallback",
                    "choices": [{"message": {"role": "assistant", "content": "ok"}}],
                },
            )
        return httpx.Response(200, text="<html>bad gateway</html>")

    client = LLMClient(
        LLMSettings(
            api_key="key",
            base_url="https://openrouter.test/api/v1",
            default_model="provider/primary",
            fallback_model="provider/fallback",
            retries=1,
            retry_backoff_seconds=0,
        ),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    res = asyncio.run(client.complete(task="agent", messages=[]))
    assert res.model == "provider/fallback"
    assert calls == 3

    # When fallback is also malformed, LLMRequestError is raised cleanly (no ValueError 500).
    client_fail = LLMClient(
        LLMSettings(
            api_key="key",
            base_url="https://openrouter.test/api/v1",
            default_model="provider/primary",
            fallback_model=None,
            retries=0,
            retry_backoff_seconds=0,
        ),
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda _req: httpx.Response(200, text="not-json")
            )
        ),
    )
    with pytest.raises(LLMRequestError):
        asyncio.run(client_fail.complete(task="agent", messages=[]))


# ---------- 5. Orchestrator: verbatim Arabic recall, localization, turn-9 flattening ----------


def test_verbatim_memory_recall_preserves_arabic_indic_digits_without_censorship(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid4()
    customer_id = uuid4()
    note_id = uuid4()
    user = AuthenticatedUser(
        id=uuid4(),
        tenant_id=tenant_id,
        name="Collector",
        email="c@example.test",
        role=Role.COLLECTOR,
    )
    note_text = "اتفقنا أن يحول العميل ١٠٠٠ جنيه يوم الجمعة بعد استلام نسخة الفاتورة بتاريخ 15/12/2026."
    note = SimpleNamespace(
        id=note_id,
        customer_id=customer_id,
        text=note_text,
        note_type="collector",
        author_id=user.id,
        source="ui",
        created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        embedding=[1.0] + [0.0] * (EMBEDDING_DIMENSION - 1),
    )

    class StubAccess:
        def __init__(self) -> None:
            self.tenant_id = tenant_id

        def list(self, model, *_conds, **_kwargs):
            return [note] if model is CustomerNote else []

        def search_vectors(self, *_args, **_kwargs):
            return []

        def insert(self, _model, values):
            payload = dict(values)
            payload.setdefault("id", uuid4())
            payload.setdefault("model", None)
            payload.setdefault("prompt_tokens", None)
            payload.setdefault("completion_tokens", None)
            payload.setdefault("cost_estimate", None)
            payload.setdefault("latency_ms", None)
            return SimpleNamespace(**payload)

    monkeypatch.setattr(
        "services.memory_tool.get_accessible_customer", lambda *_a: None
    )
    registry = ToolRegistry()
    register_memory_tool(
        registry,
        SimpleNamespace(
            embed_query=lambda _q: [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)
        ),  # type: ignore[arg-type]
        allowed_customer_id=customer_id,
    )

    class ScriptedLLM:
        def __init__(self) -> None:
            self.calls = 0

        async def complete(self, **_kwargs):
            self.calls += 1
            if self.calls == 1:
                return SimpleNamespace(
                    content=None,
                    tool_calls=[
                        {
                            "id": "call-mem-1",
                            "type": "function",
                            "function": {
                                "name": "recall_memory",
                                "arguments": json.dumps(
                                    {
                                        "query": "ماذا اتفقنا على موعد تحويل المبلغ؟",
                                        "customer_id": str(customer_id),
                                    }
                                ),
                            },
                        }
                    ],
                    model="synthetic/model",
                    prompt_tokens=5,
                    completion_tokens=5,
                    cost=Decimal("0"),
                    latency_ms=1,
                )
            return SimpleNamespace(
                content="discarded",
                tool_calls=[],
                model="synthetic/model",
                prompt_tokens=5,
                completion_tokens=5,
                cost=Decimal("0"),
                latency_ms=1,
            )

    result = asyncio.run(
        run_agent(
            llm=ScriptedLLM(),  # type: ignore[arg-type]
            registry=registry,
            access=StubAccess(),  # type: ignore[arg-type]
            user=user,
            question="ماذا اتفقنا على موعد تحويل المبلغ؟",
            language="Arabic",
            customer_id=customer_id,
            required_tool_name="recall_memory",
            required_tool_customer_id=customer_id,
        )
    )
    assert result.status == STATUS_COMPLETED
    assert note_text in result.answer
    assert "المصادر:" in result.answer
    assert f"[note:{note_id}]" in result.answer


def test_arabic_fallbacks_and_turn_9_has_no_tool_roles_when_tools_is_none() -> None:
    tenant_id = uuid4()
    user = AuthenticatedUser(
        id=uuid4(),
        tenant_id=tenant_id,
        name="Owner",
        email="o@example.test",
        role=Role.OWNER,
    )

    class StubAccess:
        def __init__(self) -> None:
            self.tenant_id = tenant_id

        def insert(self, _model, values):
            payload = dict(values)
            payload.setdefault("id", uuid4())
            payload.setdefault("model", None)
            payload.setdefault("prompt_tokens", None)
            payload.setdefault("completion_tokens", None)
            payload.setdefault("cost_estimate", None)
            payload.setdefault("latency_ms", None)
            return SimpleNamespace(**payload)

    async def fake_handler(_args, _ctx):
        return {"amount": "100.00"}

    registry = ToolRegistry()
    registry.register(
        Tool(
            name="lookup",
            description="lookup",
            input_schema={"type": "object", "properties": {}},
            output_schema={
                "type": "object",
                "properties": {"amount": {"type": "string", "unit": "EGP"}},
                "required": ["amount"],
            },
            handler=fake_handler,
        )
    )

    # 1. Arabic unverified numbers fallback
    class BadArabicLLM:
        async def complete(self, **_kwargs):
            return SimpleNamespace(
                content="المبلغ المستحق 9999 جنيه.",
                tool_calls=[],
                model="m",
                prompt_tokens=1,
                completion_tokens=1,
                cost=Decimal("0"),
                latency_ms=1,
            )

    res_fail = asyncio.run(
        run_agent(
            llm=BadArabicLLM(),  # type: ignore[arg-type]
            registry=registry,
            access=StubAccess(),  # type: ignore[arg-type]
            user=user,
            question="كم المبلغ؟",
            language="Arabic",
        )
    )
    assert res_fail.status == STATUS_UNVERIFIED_NUMBERS
    assert res_fail.answer == SAFE_NUMERIC_FALLBACK_AR

    # 2. Arabic tool-limit message + turn-9 messages contain no role="tool" or tool_calls
    seen_calls: list[dict] = []

    class LoopingLLM:
        async def complete(self, **kwargs):
            seen_calls.append(kwargs)
            return SimpleNamespace(
                content=None,
                tool_calls=[
                    {
                        "id": f"c{len(seen_calls)}",
                        "type": "function",
                        "function": {"name": "lookup", "arguments": "{}"},
                    }
                ],
                model="m",
                prompt_tokens=1,
                completion_tokens=1,
                cost=Decimal("0"),
                latency_ms=1,
            )

    res_limit = asyncio.run(
        run_agent(
            llm=LoopingLLM(),  # type: ignore[arg-type]
            registry=registry,
            access=StubAccess(),  # type: ignore[arg-type]
            user=user,
            question="كم المبلغ؟",
            language="Arabic",
        )
    )
    assert res_limit.status == STATUS_TOOL_LIMIT_EXCEEDED
    assert res_limit.answer == TOOL_LIMIT_MESSAGE_AR
    assert len(seen_calls) == MAX_TOOL_INVOCATIONS + 1
    turn9 = seen_calls[-1]
    assert turn9["tools"] is None
    assert all(msg["role"] != "tool" for msg in turn9["messages"])
    assert all("tool_calls" not in msg for msg in turn9["messages"])


# ---------- 6. Unified Customer Copilot UNMOCKED wiring integration test ----------


def test_unified_copilot_unmocked_wiring_across_domain_policy_and_memory_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "APP_SECRET_KEY", "test-secret-with-at-least-thirty-two-bytes-1234"
    )
    fake_db = _VectorInMemorySession()
    data = _seed_two_tenants(fake_db)
    tenant_id = data["tenant_a"].id
    customer = data["cust_a1"]
    owner = data["owner_a"]
    unit_vec = [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)

    invoice = Invoice(
        tenant_id=tenant_id,
        customer_id=customer.id,
        invoice_number="INV-2026-01",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 20),
        amount=Decimal("2000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    fake_db.add(invoice)
    fake_db.flush()
    fake_db.add(
        Payment(
            tenant_id=tenant_id,
            customer_id=customer.id,
            invoice_id=invoice.id,
            amount=Decimal("500.00"),
            payment_date=date(2026, 11, 25),
            method="bank_transfer",
        )
    )
    doc = Document(
        tenant_id=tenant_id,
        name="SD-002-escalation-15-days-en.md",
        type="collection_policy",
        storage_path="a/sd-002.md",
        uploaded_by=owner.id,
        effective_date=date(2026, 1, 1),
    )
    fake_db.add(doc)
    fake_db.flush()
    fake_db.add(
        DocumentChunk(
            tenant_id=tenant_id,
            document_id=doc.id,
            policy_type="collection_policy",
            section="SD-002 — §2.1 (العربية)",
            text="تتطلب الفاتورة التي تجاوز تأخرها 15 يومًا مراجعة المدير المالي.",
            effective_date=date(2026, 1, 1),
            embedding=unit_vec,
        )
    )
    note = CustomerNote(
        tenant_id=tenant_id,
        customer_id=customer.id,
        note_type="collector",
        text="اتفقنا أن يحول العميل 1500 جنيه يوم الأحد.",
        embedding=unit_vec,
        author_id=owner.id,
        source="ui",
    )
    fake_db.add(note)
    fake_db.flush()

    captured_requests: list[dict] = []

    class FakeCopilotLLM:
        async def __aenter__(self) -> FakeCopilotLLM:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def complete(self, **kwargs):
            captured_requests.append(kwargs)
            if len(captured_requests) == 1:
                return LLMResponse(
                    model="synthetic/copilot",
                    message={
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-rec",
                                "type": "function",
                                "function": {
                                    "name": "get_receivables",
                                    "arguments": json.dumps(
                                        {
                                            "customer_id": str(customer.id),
                                            "report_date": "2026-12-05",
                                        }
                                    ),
                                },
                            },
                            {
                                "id": "call-pol",
                                "type": "function",
                                "function": {
                                    "name": "retrieve_policy",
                                    "arguments": json.dumps({"query": "التصعيد"}),
                                },
                            },
                            {
                                "id": "call-mem",
                                "type": "function",
                                "function": {
                                    "name": "recall_memory",
                                    "arguments": json.dumps(
                                        {
                                            "query": "اتفاق الدفع",
                                            "customer_id": str(customer.id),
                                        }
                                    ),
                                },
                            },
                        ],
                    },
                    prompt_tokens=20,
                    completion_tokens=15,
                    cost=Decimal("0.002"),
                    latency_ms=10,
                )
            return LLMResponse(
                model="synthetic/copilot",
                message={
                    "role": "assistant",
                    "content": (
                        "الفاتورة INV-2026-01 متأخرة 15 يومًا برصيد مستحق 1,500.00 جنيه "
                        "حسب التقرير بتاريخ 2026-12-05."
                    ),
                },
                prompt_tokens=30,
                completion_tokens=20,
                cost=Decimal("0.003"),
                latency_ms=12,
            )

    class StubEmbeddings:
        def embed_query(self, _query: str) -> list[float]:
            return unit_vec

    # Note: ONLY LLMClient and embeddings are mocked; run_agent, ToolRegistry,
    # domain_tools, policy_retrieval, memory_retrieval, and post_check all run UNMOCKED!
    monkeypatch.setattr(agent_tools_api, "LLMClient", FakeCopilotLLM)

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_embedding_service] = lambda: StubEmbeddings()
    try:
        with TestClient(app) as client:
            collector_headers = _login_headers(
                client, "collector.a1@example.synthetic", "CollectorPass123!"
            )
            # Unassigned customer -> 403; cross-tenant -> 404.
            assert (
                client.post(
                    f"/api/v1/customers/{data['cust_a2'].id}/copilot/ask",
                    headers=collector_headers,
                    json={"query": "ما الوضع؟", "language": "Arabic"},
                ).status_code
                == 403
            )
            assert (
                client.post(
                    f"/api/v1/customers/{data['cust_b1'].id}/copilot/ask",
                    headers=collector_headers,
                    json={"query": "ما الوضع؟", "language": "Arabic"},
                ).status_code
                == 404
            )

            res = client.post(
                f"/api/v1/customers/{customer.id}/copilot/ask",
                headers=collector_headers,
                json={
                    "query": "ما هو رصيد العميل وهل هناك سياسة تصعيد وملاحظات؟",
                    "language": "Arabic",
                    "report_date": "2026-12-05",
                },
            )
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["status"] == "completed"
            assert "1,500.00 جنيه" in body["answer"]
            assert "15 يومًا" in body["answer"]
            assert "INV-2026-01" in body["answer"]
            assert "المصادر:" in body["answer"]
            assert body["tools_used"] == [
                "get_receivables",
                "retrieve_policy",
                "recall_memory",
            ]
            assert body["policy_citations"] == [
                {
                    "document": "SD-002-escalation-15-days-en.md",
                    "section": "SD-002 — §2.1 (العربية)",
                    "page": None,
                }
            ]
            assert len(body["memories_used"]) == 1
            assert body["memories_used"][0]["id"] == str(note.id)
            assert body["no_relevant_policy_found"] is False

            # Verify customer_id injected in system prompt and Collector wasn't advertised executive tools!
            system_prompt = captured_requests[0]["messages"][0]["content"]
            assert str(customer.id) in system_prompt
            advertised_tools = {
                t["function"]["name"] for t in captured_requests[0]["tools"]
            }
            assert "get_receivables" in advertised_tools
            assert "retrieve_policy" in advertised_tools
            assert "recall_memory" in advertised_tools
            assert "get_portfolio_kpis" not in advertised_tools
            assert "forecast_cash" not in advertised_tools
    finally:
        app.dependency_overrides.clear()


# ---------- 7. End-to-End Recommendation Generation ----------


def test_generate_recommendation_with_template_fallback_and_edit_approve_flow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "APP_SECRET_KEY", "test-secret-with-at-least-thirty-two-bytes-1234"
    )
    fake_db = _VectorInMemorySession()
    data = _seed_two_tenants(fake_db)
    tenant_id = data["tenant_a"].id
    customer = data["cust_a1"]
    owner = data["owner_a"]
    unit_vec = [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)

    invoice = Invoice(
        tenant_id=tenant_id,
        customer_id=customer.id,
        invoice_number="INV-REC-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 1),
        amount=Decimal("25000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    fake_db.add(invoice)
    doc_a = Document(
        tenant_id=tenant_id,
        name="SD-002-escalation-15-days-en.md",
        type="collection_policy",
        storage_path="a/sd-002.md",
        uploaded_by=owner.id,
        effective_date=date(2026, 1, 1),
    )
    doc_b = Document(
        tenant_id=tenant_id,
        name="SD-003-escalation-30-days-ar.md",
        type="collection_policy",
        storage_path="a/sd-003.md",
        uploaded_by=owner.id,
        effective_date=date(2026, 1, 1),
    )
    fake_db.add(doc_a)
    fake_db.add(doc_b)
    fake_db.flush()
    fake_db.add(
        DocumentChunk(
            tenant_id=tenant_id,
            document_id=doc_a.id,
            policy_type="collection_policy",
            section="SD-002 — §2.1 (English)",
            text="Review after 15 days. SYNTHETIC DEMO SAMPLE — deliberately conflicts with SD-003.",
            effective_date=date(2026, 1, 1),
            embedding=unit_vec,
        )
    )
    fake_db.add(
        DocumentChunk(
            tenant_id=tenant_id,
            document_id=doc_b.id,
            policy_type="collection_policy",
            section="SD-003 — §3.1 (English)",
            text="Review after 30 days. SYNTHETIC DEMO SAMPLE — deliberately conflicts with SD-002.",
            effective_date=date(2026, 1, 1),
            embedding=unit_vec,
        )
    )
    fake_db.flush()

    # Simulate unconfigured LLM so grounded Arabic template fallback runs cleanly!
    def unconfigured_llm():
        raise LLMConfigurationError("OPENROUTER_API_KEY must be set.")

    monkeypatch.setattr(recommendations_service, "LLMClient", unconfigured_llm)

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_embedding_service] = lambda: SimpleNamespace(
        embed_query=lambda _q: unit_vec
    )
    try:
        with TestClient(app) as client:
            owner_headers = _login_headers(
                client, "owner.a@example.synthetic", "OwnerPass123!"
            )
            collector_headers = _login_headers(
                client, "collector.a1@example.synthetic", "CollectorPass123!"
            )

            # Unassigned collector -> 403; cross-tenant -> 404.
            assert (
                client.post(
                    f"/api/v1/customers/{data['cust_a2'].id}/recommendations/generate",
                    headers=collector_headers,
                    json={"report_date": "2026-12-05"},
                ).status_code
                == 403
            )
            assert (
                client.post(
                    f"/api/v1/customers/{data['cust_b1'].id}/recommendations/generate",
                    headers=collector_headers,
                    json={"report_date": "2026-12-05"},
                ).status_code
                == 404
            )

            gen = client.post(
                f"/api/v1/customers/{customer.id}/recommendations/generate",
                headers=owner_headers,
                json={"report_date": "2026-12-05", "include_draft": True},
            )
            assert gen.status_code == 201, gen.text
            rec = gen.json()
            assert rec["status"] == "pending"
            assert rec["requires_manager_review"] is True
            assert rec["conflicting_policies"] is True
            assert rec["no_relevant_policy_found"] is False
            assert rec["has_disputed_invoices"] is False
            assert len(rec["policy_passages"]) == 2
            assert len(rec["drafts"]) == 1
            assert "25000.00 EGP" in rec["drafts"][0]["original_text"]
            assert "INV-REC-1" in rec["drafts"][0]["original_text"]
            assert "2026-11-01" in rec["drafts"][0]["original_text"]

            # Audit log recorded recommendation.created
            assert any(
                entry.entity_id == rec["id"]
                and entry.action == "recommendation.created"
                for entry in fake_db.tables[AuditLog]
            )

            # Edit & Approve works end-to-end on the generated draft!
            edited = client.post(
                f"/api/v1/collection/recommendations/{rec['id']}/approve",
                headers=owner_headers,
                json={
                    "edited_text": "نرجو مراجعة الفاتورة INV-REC-1 بمبلغ 25000.00 EGP.",
                    "reason": "Simplified wording for WhatsApp",
                },
            )
            assert edited.status_code == 200, edited.text
            assert edited.json()["status"] == "edited"
            assert edited.json()["conflicting_policies"] is True
    finally:
        app.dependency_overrides.clear()


# ---------- 8. Draft generator: repair pass & English customer name ratio ----------


def test_draft_generator_repairs_once_and_allows_long_english_company_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid4()
    customer_id = uuid4()
    invoice_id = uuid4()
    long_name = "Alexandria International Pharmaceuticals Distribution Company Ltd"
    customer = SimpleNamespace(
        id=customer_id,
        tenant_id=tenant_id,
        name=long_name,
        tier="regular",
    )
    invoice = SimpleNamespace(
        id=invoice_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-LONG-2026",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 20),
        amount=Decimal("1000.00"),
        status="open",
    )
    rule = TriggeredPolicyRule(
        id=uuid4(),
        name="Manager Review",
        rule_type="review_required",
        condition={"days_overdue": {"gt": 10}},
        outcome={"requires_manager_review": True},
        citation=PolicyCitation("SD-002", "§2.1", None),
    )
    seen_policy_kwargs: dict = {}

    def stub_retrieve_policy(query, _access, _emb, **kwargs):
        seen_policy_kwargs["query"] = query
        seen_policy_kwargs.update(kwargs)
        return PolicyRetrievalResult(
            query=query,
            passages=(),
            triggered_rules=(rule,),
            no_relevant_policy_found=True,
            requires_human_review=False,
            conflict_citations=(),
        )

    monkeypatch.setattr(
        "services.draft_generator.retrieve_policy", stub_retrieve_policy
    )

    class RepairingLLM:
        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def complete(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                # Wrong balance (999.00) -> triggers single repair pass
                content = (
                    f"السادة {long_name}، يرجى سداد 999.00 EGP للفاتورة INV-LONG-2026."
                )
            else:
                # Repaired with exact balance 1000.00 EGP; short Arabic text + long English name
                content = (
                    f"السادة {long_name}، يرجى سداد 1000.00 EGP للفاتورة INV-LONG-2026."
                )
            return LLMResponse(
                model="synthetic/draft",
                message={"content": content},
                prompt_tokens=10,
                completion_tokens=10,
                cost=Decimal("0.001"),
                latency_ms=5,
            )

    class StubAccess:
        def get(self, model, record_id):
            if model is Invoice and record_id == invoice_id:
                return invoice
            return None

        def list(self, *_args, **_kwargs):
            return []

        def insert(self, _model, values):
            payload = dict(values)
            payload.setdefault("id", uuid4())
            payload.update(
                model=None,
                prompt_tokens=None,
                completion_tokens=None,
                cost_estimate=None,
                latency_ms=None,
            )
            return SimpleNamespace(**payload)

    llm = RepairingLLM()
    res = asyncio.run(
        generate_customer_draft(
            llm=llm,  # type: ignore[arg-type]
            embeddings=SimpleNamespace(),  # type: ignore[arg-type]
            access=StubAccess(),  # type: ignore[arg-type]
            user=AuthenticatedUser(
                id=uuid4(),
                tenant_id=tenant_id,
                name="Owner",
                email="o@example.test",
                role=Role.OWNER,
            ),
            customer=customer,  # type: ignore[arg-type]
            invoice_id=invoice_id,
            requested_tone="friendly",
            report_date=date(2026, 12, 2),
        )
    )
    assert len(llm.calls) == 2
    assert "1000.00 EGP" in res.draft
    assert seen_policy_kwargs["customer_id"] == customer_id
    assert seen_policy_kwargs["as_of"] == date(2026, 12, 2)
    assert "friendly" in seen_policy_kwargs["query"]
    assert "strategic" not in seen_policy_kwargs["query"]
    first_user_payload = json.loads(llm.calls[0]["messages"][1]["content"])
    assert (
        first_user_payload["policy_context"]["triggered_rules"][0]["name"]
        == "Manager Review"
    )


# ---------- 9. Column mapping: Egyptian phones, currency amounts, code fences ----------


def test_column_mapping_masks_egyptian_phones_currency_amounts_and_parses_fences() -> (
    None
):
    assert _mask_value("01001234567") == "<PHONE>"
    assert _mask_value("+20 100 123 4567") == "<PHONE>"
    assert _mask_value("EGP 12,500.00") == "<NUMBER>"
    assert _mask_value("12,500 ج.م") == "<NUMBER>"
    assert _mask_value("12,500.00 جنيه") == "<NUMBER>"
    assert _mask_value("125000.50") == "<NUMBER>"

    parsed = _parse_mapping(
        '```json\n{"mapping":{"customer_name":"column_1"}}\n```',
        ["column_1"],
        ["اسم العميل"],
        {"customer_name"},
    )
    assert parsed == {"customer_name": "اسم العميل"}
