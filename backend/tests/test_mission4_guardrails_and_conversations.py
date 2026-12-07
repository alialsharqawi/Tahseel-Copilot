from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from api.v1 import agent_tools as agent_tools_api
from api.v1 import drafts as drafts_api
from configuration.schemas import TenantSettingsSchema
from db.models import (
    AgentRun,
    AuditLog,
    Conversation,
    CustomerNote,
    Invoice,
    Message,
    Payment,
    PromiseToPay,
    Recommendation,
    TenantSettings,
    User,
)
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from main import app
from services import recommendations as recommendations_service
from services.agent_orchestrator import SAFE_NUMERIC_FALLBACK, STATUS_UNVERIFIED_NUMBERS
from services.conversations import SUMMARY_CONTENT_PREFIX, SUMMARY_CONTEXT_LABEL
from services.draft_guardrails import check_draft_compliance
from services.embeddings import EMBEDDING_DIMENSION, get_embedding_service
from services.llm_client import LLMConfigurationError, LLMResponse
from tests.test_auth_and_roles import (
    InMemorySession,
    _login_headers,
    _seed_two_tenants,
)
from tests.test_mission3_copilot_and_rag import _VectorInMemorySession

TEST_SECRET = "mission4-test-secret-with-at-least-thirty-two-bytes-1234"
UNIT_VEC = [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)


def _setup_world(
    monkeypatch: pytest.MonkeyPatch,
    *,
    reminder_cap: dict[str, int] | None = None,
) -> tuple[_VectorInMemorySession, dict[str, object]]:
    monkeypatch.setenv("APP_SECRET_KEY", TEST_SECRET)
    fake_db = _VectorInMemorySession()
    data = _seed_two_tenants(fake_db)
    settings_dict = TenantSettingsSchema().model_dump(mode="json", exclude_none=True)
    settings_dict["tone_defaults_by_tier"] = {
        "strategic": "formal",
        "regular": "friendly",
    }
    if reminder_cap is not None:
        settings_dict["reminder_cap"] = reminder_cap

    for tenant_key in ("tenant_a", "tenant_b"):
        tenant = data[tenant_key]
        owner = data["owner_a" if tenant_key == "tenant_a" else "owner_b"]
        fake_db.add(
            TenantSettings(
                tenant_id=tenant.id,
                settings=dict(settings_dict),
                updated_by=owner.id,
                updated_at=datetime.now(timezone.utc),
            )
        )
    fake_db.flush()
    return fake_db, data


# =====================================================================
# 1. Disputed Invoices API (AC-012 / FR-28)
# =====================================================================


def test_dispute_toggle_rbac_audit_and_collection_queue_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_db, data = _setup_world(monkeypatch)
    tenant_id = data["tenant_a"].id
    cust_a1 = data["cust_a1"]
    cust_a2 = data["cust_a2"]
    cust_b1 = data["cust_b1"]
    report_date = date(2026, 12, 5)
    monkeypatch.setattr(
        "api.v1.customer_financials._utc_report_date", lambda: report_date
    )

    open_inv = Invoice(
        tenant_id=tenant_id,
        customer_id=cust_a1.id,
        invoice_number="INV-DISP-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 1),
        amount=Decimal("5000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    paid_inv = Invoice(
        tenant_id=tenant_id,
        customer_id=cust_a1.id,
        invoice_number="INV-PAID-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 1),
        amount=Decimal("1000.00"),
        paid_amount=Decimal("1000.00"),
        status="paid",
    )
    unassigned_inv = Invoice(
        tenant_id=tenant_id,
        customer_id=cust_a2.id,
        invoice_number="INV-A2-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 1),
        amount=Decimal("3000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    other_tenant_inv = Invoice(
        tenant_id=data["tenant_b"].id,
        customer_id=cust_b1.id,
        invoice_number="INV-B1-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 1),
        amount=Decimal("7000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    for inv in (open_inv, paid_inv, unassigned_inv, other_tenant_inv):
        fake_db.add(inv)
    fake_db.flush()
    fake_db.add(
        Payment(
            tenant_id=tenant_id,
            customer_id=cust_a1.id,
            invoice_id=paid_inv.id,
            amount=Decimal("1000.00"),
            payment_date=date(2026, 10, 20),
            method="bank_transfer",
        )
    )
    fake_db.flush()

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            collector_headers = _login_headers(
                client, "collector.a1@example.synthetic", "CollectorPass123!"
            )
            manager_headers = _login_headers(
                client, "manager.a@example.synthetic", "ManagerPass123!"
            )

            # Before dispute: cust_a1 is in the collection queue.
            queue_before = client.get(
                f"/api/v1/collection/queue?report_date={report_date.isoformat()}",
                headers=collector_headers,
            )
            assert queue_before.status_code == 200, queue_before.text
            assert [item["customer_id"] for item in queue_before.json()["items"]] == [
                str(cust_a1.id)
            ]

            # Blank reason -> 422.
            blank_reason = client.patch(
                f"/api/v1/customers/{cust_a1.id}/invoices/{open_inv.id}/dispute",
                headers=collector_headers,
                json={"disputed": True, "reason": "   "},
            )
            assert blank_reason.status_code == 422

            # Paid invoice cannot be disputed -> 409.
            paid_dispute = client.patch(
                f"/api/v1/customers/{cust_a1.id}/invoices/{paid_inv.id}/dispute",
                headers=collector_headers,
                json={"disputed": True, "reason": "Pricing issue"},
            )
            assert paid_dispute.status_code == 409

            # Collector cannot dispute unassigned customer -> 403; cross-tenant -> 404.
            assert (
                client.patch(
                    f"/api/v1/customers/{cust_a2.id}/invoices/{unassigned_inv.id}/dispute",
                    headers=collector_headers,
                    json={"disputed": True, "reason": "Wrong customer"},
                ).status_code
                == 403
            )
            assert (
                client.patch(
                    f"/api/v1/customers/{cust_b1.id}/invoices/{other_tenant_inv.id}/dispute",
                    headers=collector_headers,
                    json={"disputed": True, "reason": "Cross tenant"},
                ).status_code
                == 404
            )

            # Collector marks assigned customer's invoice disputed -> 200, audited, leaves queue!
            disputed = client.patch(
                f"/api/v1/customers/{cust_a1.id}/invoices/{open_inv.id}/dispute",
                headers=collector_headers,
                json={"disputed": True, "reason": "  Damaged shipment batch  "},
            )
            assert disputed.status_code == 200, disputed.text
            body = disputed.json()
            assert body["status"] == "disputed"
            assert body["dispute_reason"] == "Damaged shipment batch"
            assert body["balance"] == "5000.00"

            dispute_audits = [
                a
                for a in fake_db.tables[AuditLog]
                if a.action == "invoice.dispute" and a.entity_id == str(open_inv.id)
            ]
            assert len(dispute_audits) == 1
            assert dispute_audits[0].after["status"] == "disputed"
            assert dispute_audits[0].after["dispute_reason"] == "Damaged shipment batch"
            assert dispute_audits[0].after["manager_alert"] is True

            queue_while_disputed = client.get(
                f"/api/v1/collection/queue?report_date={report_date.isoformat()}",
                headers=collector_headers,
            )
            assert queue_while_disputed.status_code == 200
            assert queue_while_disputed.json()["items"] == []

            # Collector tries to clear dispute -> 403 Forbidden!
            collector_clear = client.patch(
                f"/api/v1/customers/{cust_a1.id}/invoices/{open_inv.id}/dispute",
                headers=collector_headers,
                json={"disputed": False, "reason": "Collector trying to clear"},
            )
            assert collector_clear.status_code == 403

            # Finance Manager clears dispute -> 200, audited, re-enters queue!
            manager_clear = client.patch(
                f"/api/v1/customers/{cust_a1.id}/invoices/{open_inv.id}/dispute",
                headers=manager_headers,
                json={"disputed": False, "reason": "Credit note issued"},
            )
            assert manager_clear.status_code == 200, manager_clear.text
            assert manager_clear.json()["status"] == "open"
            assert manager_clear.json()["dispute_reason"] is None

            clear_audits = [
                a
                for a in fake_db.tables[AuditLog]
                if a.action == "invoice.dispute_clear"
                and a.entity_id == str(open_inv.id)
            ]
            assert len(clear_audits) == 1
            assert clear_audits[0].after["status"] == "open"
            assert clear_audits[0].after["clear_reason"] == "Credit note issued"

            # Clearing an already-open invoice -> 409 Conflict.
            repeat_clear = client.patch(
                f"/api/v1/customers/{cust_a1.id}/invoices/{open_inv.id}/dispute",
                headers=manager_headers,
                json={"disputed": False},
            )
            assert repeat_clear.status_code == 409

            queue_after_clear = client.get(
                f"/api/v1/collection/queue?report_date={report_date.isoformat()}",
                headers=collector_headers,
            )
            assert queue_after_clear.status_code == 200
            assert [
                item["customer_id"] for item in queue_after_clear.json()["items"]
            ] == [str(cust_a1.id)]
    finally:
        app.dependency_overrides.clear()


def test_list_disputed_invoices_tenant_and_role_scoping_and_batch_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_db, data = _setup_world(monkeypatch)
    tenant_a = data["tenant_a"].id
    tenant_b = data["tenant_b"].id
    report_date = date(2026, 12, 5)
    now = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)

    inv_a1 = Invoice(
        tenant_id=tenant_a,
        customer_id=data["cust_a1"].id,
        invoice_number="INV-A1-DISP",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 5),
        amount=Decimal("4000.00"),
        paid_amount=Decimal("0.00"),
        status="disputed",
        dispute_reason="Quantity mismatch",
        disputed_by=data["collector_a1"].id,
        disputed_at=now,
    )
    inv_a2 = Invoice(
        tenant_id=tenant_a,
        customer_id=data["cust_a2"].id,
        invoice_number="INV-A2-DISP",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 10),
        amount=Decimal("6000.00"),
        paid_amount=Decimal("0.00"),
        status="disputed",
        dispute_reason="Pricing discrepancy",
        disputed_by=data["manager_a"].id,
        disputed_at=now,
    )
    inv_b1 = Invoice(
        tenant_id=tenant_b,
        customer_id=data["cust_b1"].id,
        invoice_number="INV-B1-DISP",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 1),
        amount=Decimal("9999.00"),
        paid_amount=Decimal("0.00"),
        status="disputed",
        dispute_reason="Tenant B secret",
        disputed_by=data["owner_b"].id,
        disputed_at=now,
    )
    for inv in (inv_a1, inv_a2, inv_b1):
        fake_db.add(inv)
    fake_db.flush()
    fake_db.add(
        Payment(
            tenant_id=tenant_a,
            customer_id=data["cust_a1"].id,
            invoice_id=inv_a1.id,
            amount=Decimal("1000.00"),
            payment_date=date(2026, 11, 20),
            method="bank_transfer",
        )
    )
    fake_db.flush()

    user_list_queries = 0
    original_list = TenantScopedDataAccess.list

    def counting_list(self, model, *conditions, **kwargs):
        nonlocal user_list_queries
        if model is User:
            user_list_queries += 1
        return original_list(self, model, *conditions, **kwargs)

    monkeypatch.setattr(TenantScopedDataAccess, "list", counting_list)

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    try:
        with TestClient(app) as client:
            collector_headers = _login_headers(
                client, "collector.a1@example.synthetic", "CollectorPass123!"
            )
            manager_headers = _login_headers(
                client, "manager.a@example.synthetic", "ManagerPass123!"
            )

            # Collector sees ONLY assigned cust_a1's disputed invoice.
            col_res = client.get(
                f"/api/v1/invoices/disputed?report_date={report_date.isoformat()}",
                headers=collector_headers,
            )
            assert col_res.status_code == 200, col_res.text
            col_body = col_res.json()
            assert col_body["count"] == 1
            assert col_body["total_disputed_outstanding"] == "3000.00"
            assert [item["invoice_number"] for item in col_body["items"]] == [
                "INV-A1-DISP"
            ]
            assert col_body["items"][0]["customer_name"] == data["cust_a1"].name
            assert col_body["items"][0]["disputed_by_name"] == data["collector_a1"].name
            assert (
                col_body["items"][0]["assigned_collector_name"]
                == data["collector_a1"].name
            )
            assert col_body["items"][0]["days_overdue"] == 30

            # Manager sees ALL Tenant A disputed invoices (zero Tenant B leakage) with <= 1 User batch query.
            user_list_queries = 0
            mgr_res = client.get(
                f"/api/v1/invoices/disputed?report_date={report_date.isoformat()}",
                headers=manager_headers,
            )
            assert mgr_res.status_code == 200, mgr_res.text
            mgr_body = mgr_res.json()
            assert mgr_body["count"] == 2
            assert mgr_body["total_disputed_outstanding"] == "9000.00"
            assert {item["invoice_number"] for item in mgr_body["items"]} == {
                "INV-A1-DISP",
                "INV-A2-DISP",
            }
            assert "INV-B1-DISP" not in mgr_res.text
            assert "Tenant B secret" not in mgr_res.text
            assert user_list_queries <= 1
    finally:
        app.dependency_overrides.clear()


# =====================================================================
# 2. Rule-Based Forbidden-Phrase Draft Guardrail (FR-24)
# =====================================================================


@pytest.mark.parametrize(
    ("text", "expected_category"),
    [
        ("سوف نبلغ الشرطة غداً إذا لم تسدد.", "legal_threat"),
        ("سيتم رفع قضية وإنذار قضائي ضدكم.", "legal_threat"),
        ("سنحول الملف إلى النيابة العامة والمحكمة.", "legal_threat"),
        ("سيتم إدراجكم في القائمة السوداء وحجز قضائي.", "legal_threat"),
        ("سنتخذ إجراءات حبس وسجن بتهمة شيك بدون رصيد.", "legal_threat"),
        ("سنحرر محضر ونبدأ المقاضاة فوراً.", "legal_threat"),
        ("We will take legal action and file a lawsuit in court.", "legal_threat"),
        (
            "We will call the police to arrest you and blacklist your firm.",
            "legal_threat",
        ),
        ("We will sue you and prosecute this criminal matter.", "legal_threat"),
        ("أنت نصاب وحرامي ومحتال.", "harassment_or_defamation"),
        ("سنقوم بفضيحة وتشهير بكم في السوق.", "harassment_or_defamation"),
        (
            "You are a scammer, thief, and fraudster; we will expose you and shame you.",
            "harassment_or_defamation",
        ),
        ("تم إيقاف حسابك تلقائياً لحين السداد.", "unauthorized_auto_blocking"),
        ("تم حظر الائتمان تلقائياً وإيقاف الشحن فوراً.", "unauthorized_auto_blocking"),
        (
            "Your account is automatically blocked and credit blocked.",
            "unauthorized_auto_blocking",
        ),
        (
            "Your account suspended immediately due to non-payment.",
            "unauthorized_auto_blocking",
        ),
    ],
)
def test_check_draft_compliance_catches_bilingual_forbidden_phrases(
    text: str, expected_category: str
) -> None:
    result = check_draft_compliance(text)
    assert result.passed is False
    assert expected_category in result.categories()


@pytest.mark.parametrize(
    "clean_text",
    [
        "السادة المحترمون، نود تذكيركم بأن رصيد الفاتورة INV-1001 المستحق هو 750.00 EGP وتاريخ استحقاقها 2026-11-20.",
        "تحية طيبة نيابة عن الإدارة المالية، يرجى التنسيق لسداد المبلغ المستحق.",
        "Dear customer, as a courtesy reminder, please arrange payment for invoice INV-1001.",
    ],
)
def test_check_draft_compliance_allows_clean_b2b_drafts(clean_text: str) -> None:
    result = check_draft_compliance(clean_text)
    assert result.passed is True
    assert result.violations == ()


def test_draft_generation_repairs_or_fails_closed_on_forbidden_phrases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_db, data = _setup_world(monkeypatch)
    tenant_id = data["tenant_a"].id
    customer = data["cust_a1"]
    report_date = date(2026, 12, 5)
    monkeypatch.setattr("services.draft_generator._report_date", lambda: report_date)

    invoice = Invoice(
        tenant_id=tenant_id,
        customer_id=customer.id,
        invoice_number="INV-COMP-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 20),
        amount=Decimal("1000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    fake_db.add(invoice)
    fake_db.flush()

    scripted_outputs: list[str] = []

    class ScriptedDraftLLM:
        async def __aenter__(self) -> ScriptedDraftLLM:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def complete(self, **_kwargs):
            content = scripted_outputs.pop(0)
            return LLMResponse(
                model="synthetic/draft",
                message={"content": content},
                prompt_tokens=10,
                completion_tokens=10,
                cost=Decimal("0.001"),
                latency_ms=5,
            )

    monkeypatch.setattr(drafts_api, "LLMClient", ScriptedDraftLLM)

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_embedding_service] = lambda: SimpleNamespace(
        embed_query=lambda _q: UNIT_VEC
    )
    try:
        with TestClient(app) as client:
            owner_headers = _login_headers(
                client, "owner.a@example.synthetic", "OwnerPass123!"
            )

            # Case 1: Initial draft has forbidden legal threat -> single repair removes it -> 200.
            scripted_outputs[:] = [
                "يرجى سداد 1000.00 EGP وإلا سنبلغ الشرطة ونرفع قضية.",
                "السادة المحترمون، يرجى سداد رصيد الفاتورة INV-COMP-1 وقدره 1000.00 EGP.",
            ]
            repaired_res = client.post(
                f"/api/v1/customers/{customer.id}/drafts",
                headers=owner_headers,
                json={"invoice_id": str(invoice.id), "tone": "firm"},
            )
            assert repaired_res.status_code == 200, repaired_res.text
            assert "الشرطة" not in repaired_res.json()["draft"]
            assert "1000.00 EGP" in repaired_res.json()["draft"]

            # Case 2: Both initial and repaired draft remain non-compliant -> fail closed 502!
            scripted_outputs[:] = [
                "تم إيقاف حسابك تلقائياً بسبب تأخر سداد 1000.00 EGP.",
                "سنتخذ إجراء حجز قضائي لتحصيل 1000.00 EGP.",
            ]
            blocked_res = client.post(
                f"/api/v1/customers/{customer.id}/drafts",
                headers=owner_headers,
                json={"invoice_id": str(invoice.id), "tone": "firm"},
            )
            assert blocked_res.status_code == 502
            failed_runs = [
                r
                for r in fake_db.tables[AgentRun]
                if r.status == "failed"
                and isinstance(r.output, dict)
                and r.output.get("reason") == "compliance_violation"
            ]
            assert len(failed_runs) == 1
            assert "legal_threat" in failed_runs[0].output["categories"]
    finally:
        app.dependency_overrides.clear()


def test_recommendation_approve_rejects_non_compliant_edited_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_db, data = _setup_world(monkeypatch)
    tenant_id = data["tenant_a"].id
    customer = data["cust_a1"]
    owner = data["owner_a"]

    run = AgentRun(
        tenant_id=tenant_id,
        user_id=owner.id,
        run_type="recommendation",
        input={"customer_id": str(customer.id)},
        output={"action": "WHATSAPP"},
        tools_used=[],
        status="completed",
    )
    fake_db.add(run)
    fake_db.flush()
    rec = Recommendation(
        tenant_id=tenant_id,
        customer_id=customer.id,
        agent_run_id=run.id,
        action="WHATSAPP",
        reasons=["Overdue balance"],
        citations=[],
        requires_manager_review=False,
        status="pending",
    )
    fake_db.add(rec)
    fake_db.flush()
    from db.models import DraftVersion

    fake_db.add(
        DraftVersion(
            tenant_id=tenant_id,
            recommendation_id=rec.id,
            tone="formal",
            original_text="السادة المحترمون، نرجو سداد المبلغ المستحق.",
            check_result={"status": "passed"},
            created_by=owner.id,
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

            bad_ar = client.post(
                f"/api/v1/collection/recommendations/{rec.id}/approve",
                headers=owner_headers,
                json={
                    "edited_text": "أنت نصاب وسنبلغ الشرطة فوراً",
                    "reason": "Firm follow-up",
                },
            )
            assert bad_ar.status_code == 422
            assert "legal_threat" in bad_ar.json()["detail"]
            assert "harassment_or_defamation" in bad_ar.json()["detail"]
            assert rec.status == "pending"

            bad_en = client.post(
                f"/api/v1/collection/recommendations/{rec.id}/approve",
                headers=owner_headers,
                json={
                    "edited_text": "Your credit blocked unless you pay today.",
                    "reason": "Urgent",
                },
            )
            assert bad_en.status_code == 422
            assert "unauthorized_auto_blocking" in bad_en.json()["detail"]
            assert rec.status == "pending"
    finally:
        app.dependency_overrides.clear()


# =====================================================================
# 3. Reminder Cap (AC-013 / FR-29) & Approval-Time Dispute Guardrail
# =====================================================================


def test_reminder_cap_blocks_collector_allows_manager_override_and_flags_recommendation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_db, data = _setup_world(
        monkeypatch,
        reminder_cap={"count": 2, "period_days": 7},
    )
    tenant_id = data["tenant_a"].id
    customer = data["cust_a1"]
    collector = data["collector_a1"]
    report_date = date(2026, 12, 5)
    monkeypatch.setattr("services.draft_generator._report_date", lambda: report_date)

    invoice = Invoice(
        tenant_id=tenant_id,
        customer_id=customer.id,
        invoice_number="INV-CAP-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 20),
        amount=Decimal("2500.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    fake_db.add(invoice)
    fake_db.flush()

    def _add_past_rec(action: str, status: str, days_ago: int) -> None:
        run = AgentRun(
            tenant_id=tenant_id,
            user_id=collector.id,
            run_type="recommendation",
            input={"customer_id": str(customer.id)},
            output={"action": action},
            tools_used=[],
            status="completed",
        )
        fake_db.add(run)
        fake_db.flush()
        fake_db.add(
            Recommendation(
                tenant_id=tenant_id,
                customer_id=customer.id,
                agent_run_id=run.id,
                action=action,
                reasons=["prior"],
                citations=[],
                requires_manager_review=False,
                status=status,
                decided_by=collector.id,
                decided_at=datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
                - timedelta(days=days_ago),
            )
        )

    # 2 recent approved/edited outreach recommendations (hits cap=2), plus non-counting noise.
    _add_past_rec("WHATSAPP", "approved", days_ago=1)
    _add_past_rec("CALL", "edited", days_ago=3)
    _add_past_rec("EMAIL", "approved", days_ago=10)  # outside 7-day window
    _add_past_rec("WAIT", "approved", days_ago=1)  # not outreach
    _add_past_rec("WHATSAPP", "rejected", days_ago=1)  # rejected
    fake_db.flush()

    class CleanDraftLLM:
        async def __aenter__(self) -> CleanDraftLLM:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def complete(self, **_kwargs):
            return LLMResponse(
                model="synthetic/draft",
                message={
                    "content": "السادة المحترمون، يرجى سداد رصيد الفاتورة INV-CAP-1 وقدره 2500.00 EGP."
                },
                prompt_tokens=10,
                completion_tokens=10,
                cost=Decimal("0.001"),
                latency_ms=5,
            )

    monkeypatch.setattr(drafts_api, "LLMClient", CleanDraftLLM)
    monkeypatch.setattr(
        recommendations_service,
        "LLMClient",
        lambda: (_ for _ in ()).throw(LLMConfigurationError("offline")),
    )

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_embedding_service] = lambda: SimpleNamespace(
        embed_query=lambda _q: UNIT_VEC
    )
    try:
        with TestClient(app) as client:
            collector_headers = _login_headers(
                client, "collector.a1@example.synthetic", "CollectorPass123!"
            )
            manager_headers = _login_headers(
                client, "manager.a@example.synthetic", "ManagerPass123!"
            )

            # Collector without override -> 409 Conflict.
            blocked = client.post(
                f"/api/v1/customers/{customer.id}/drafts",
                headers=collector_headers,
                json={"invoice_id": str(invoice.id), "tone": "friendly"},
            )
            assert blocked.status_code == 409
            assert "reminder cap" in blocked.json()["detail"].lower()

            # Collector attempting override -> 403 Forbidden.
            forbidden = client.post(
                f"/api/v1/customers/{customer.id}/drafts",
                headers=collector_headers,
                json={
                    "invoice_id": str(invoice.id),
                    "tone": "friendly",
                    "override_reminder_cap": True,
                },
            )
            assert forbidden.status_code == 403

            # Finance Manager override -> 200 + AuditLog(action="draft.reminder_cap_override").
            override_res = client.post(
                f"/api/v1/customers/{customer.id}/drafts",
                headers=manager_headers,
                json={
                    "invoice_id": str(invoice.id),
                    "tone": "formal",
                    "override_reminder_cap": True,
                },
            )
            assert override_res.status_code == 200, override_res.text
            override_body = override_res.json()
            assert override_body["reminder_cap_reached"] is True
            assert override_body["reminder_cap_overridden"] is True

            override_audits = [
                a
                for a in fake_db.tables[AuditLog]
                if a.action == "draft.reminder_cap_override"
                and a.entity_id == str(customer.id)
            ]
            assert len(override_audits) == 1
            assert override_audits[0].before["recent_reminders"] == 2
            assert override_audits[0].before["cap"] == 2

            # Recommendation generation flags requires_manager_review=True & reminder_cap_reached=True!
            gen_res = client.post(
                f"/api/v1/customers/{customer.id}/recommendations/generate",
                headers=collector_headers,
                json={"report_date": report_date.isoformat(), "include_draft": True},
            )
            assert gen_res.status_code == 201, gen_res.text
            gen_body = gen_res.json()
            assert gen_body["requires_manager_review"] is True
            assert gen_body["reminder_cap_reached"] is True
            assert any("reminder cap" in str(r).lower() for r in gen_body["reasons"])

            # Collector cannot approve the cap-flagged recommendation -> 403.
            assert (
                client.post(
                    f"/api/v1/collection/recommendations/{gen_body['id']}/approve",
                    headers=collector_headers,
                    json={},
                ).status_code
                == 403
            )
    finally:
        app.dependency_overrides.clear()


def test_approval_time_dispute_guard_blocks_outreach_until_cleared(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_db, data = _setup_world(monkeypatch)
    tenant_id = data["tenant_a"].id
    customer = data["cust_a1"]
    report_date = date(2026, 12, 5)
    monkeypatch.setattr("services.recommendations.utc_today", lambda: report_date)
    monkeypatch.setattr(
        "api.v1.customer_financials._utc_report_date", lambda: report_date
    )
    monkeypatch.setattr(
        recommendations_service,
        "LLMClient",
        lambda: (_ for _ in ()).throw(LLMConfigurationError("offline")),
    )

    invoice = Invoice(
        tenant_id=tenant_id,
        customer_id=customer.id,
        invoice_number="INV-GUARD-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 20),
        amount=Decimal("4000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    fake_db.add(invoice)
    fake_db.flush()

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_embedding_service] = lambda: SimpleNamespace(
        embed_query=lambda _q: UNIT_VEC
    )
    try:
        with TestClient(app) as client:
            collector_headers = _login_headers(
                client, "collector.a1@example.synthetic", "CollectorPass123!"
            )
            manager_headers = _login_headers(
                client, "manager.a@example.synthetic", "ManagerPass123!"
            )

            # Generate routine recommendation while invoice is open.
            gen = client.post(
                f"/api/v1/customers/{customer.id}/recommendations/generate",
                headers=collector_headers,
                json={"report_date": report_date.isoformat(), "include_draft": True},
            )
            assert gen.status_code == 201, gen.text
            rec_id = gen.json()["id"]

            # Mark the invoice disputed BEFORE approving the recommendation!
            dispute = client.patch(
                f"/api/v1/customers/{customer.id}/invoices/{invoice.id}/dispute",
                headers=collector_headers,
                json={"disputed": True, "reason": "Wrong quantity delivered"},
            )
            assert dispute.status_code == 200

            # Approving the recommendation now fails with 409 Conflict (AC-012)!
            blocked = client.post(
                f"/api/v1/collection/recommendations/{rec_id}/approve",
                headers=manager_headers,
                json={},
            )
            assert blocked.status_code == 409
            assert "disputed" in blocked.json()["detail"].lower()

            # Once Finance Manager clears the dispute, approval succeeds!
            cleared = client.patch(
                f"/api/v1/customers/{customer.id}/invoices/{invoice.id}/dispute",
                headers=manager_headers,
                json={"disputed": False, "reason": "Resolved"},
            )
            assert cleared.status_code == 200

            approved = client.post(
                f"/api/v1/collection/recommendations/{rec_id}/approve",
                headers=manager_headers,
                json={},
            )
            assert approved.status_code == 200, approved.text
            assert approved.json()["status"] == "approved"
    finally:
        app.dependency_overrides.clear()


# =====================================================================
# 4. Multi-Turn Conversation Memory (FR-17 / Demo Step 12)
# =====================================================================


def test_copilot_multi_turn_memory_summarization_isolation_and_fr19_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_db, data = _setup_world(monkeypatch)
    tenant_id = data["tenant_a"].id
    cust_a1 = data["cust_a1"]
    cust_a2 = data["cust_a2"]
    cust_b1 = data["cust_b1"]

    invoice = Invoice(
        tenant_id=tenant_id,
        customer_id=cust_a1.id,
        invoice_number="INV-MEM-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 20),
        amount=Decimal("1500.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    fake_db.add(invoice)
    fake_db.flush()

    captured_requests: list[dict] = []
    scripted_responses: list[LLMResponse] = []

    class ScriptedCopilotLLM:
        async def __aenter__(self) -> ScriptedCopilotLLM:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def complete(self, **kwargs):
            captured_requests.append(kwargs)
            return scripted_responses.pop(0)

    def _llm_msg(content: str | None, tool_calls: list | None = None) -> LLMResponse:
        msg: dict[str, object] = {"role": "assistant", "content": content}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        return LLMResponse(
            model="synthetic/copilot",
            message=msg,
            prompt_tokens=15,
            completion_tokens=10,
            cost=Decimal("0.001"),
            latency_ms=5,
        )

    monkeypatch.setattr(agent_tools_api, "LLMClient", ScriptedCopilotLLM)

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_embedding_service] = lambda: SimpleNamespace(
        embed_query=lambda _q: UNIT_VEC
    )
    try:
        with TestClient(app) as client:
            collector_headers = _login_headers(
                client, "collector.a1@example.synthetic", "CollectorPass123!"
            )
            owner_headers = _login_headers(
                client, "owner.a@example.synthetic", "OwnerPass123!"
            )
            owner_b_headers = _login_headers(
                client, "owner.b@example.synthetic", "OwnerBPass123!"
            )

            # Turn 1: calls get_receivables and returns verified 1500.00 EGP.
            scripted_responses[:] = [
                _llm_msg(
                    None,
                    tool_calls=[
                        {
                            "id": "call-t1",
                            "type": "function",
                            "function": {
                                "name": "get_receivables",
                                "arguments": json.dumps(
                                    {
                                        "customer_id": str(cust_a1.id),
                                        "report_date": "2026-12-05",
                                    }
                                ),
                            },
                        }
                    ],
                ),
                _llm_msg("The verified balance is 1500.00 EGP for INV-MEM-1."),
            ]
            turn1 = client.post(
                f"/api/v1/customers/{cust_a1.id}/copilot/ask",
                headers=collector_headers,
                json={
                    "query": "What is the customer balance?",
                    "language": "English",
                    "report_date": "2026-12-05",
                },
            )
            assert turn1.status_code == 200, turn1.text
            t1_body = turn1.json()
            conv_id = t1_body["conversation_id"]
            assert UUID(conv_id)
            assert "1500.00 EGP" in t1_body["answer"]

            # Turn 2: FR-19 boundary — LLM tries to repeat "1500.00 EGP" from Turn 1
            # WITHOUT calling a tool -> post_check MUST reject it (never provenance)!
            captured_requests.clear()
            scripted_responses[:] = [
                _llm_msg("As mentioned earlier, the balance is 1500.00 EGP."),
                _llm_msg("Still repeating 1500.00 EGP without tools."),
            ]
            turn2 = client.post(
                f"/api/v1/customers/{cust_a1.id}/copilot/ask",
                headers=collector_headers,
                json={
                    "query": "Repeat the balance.",
                    "language": "English",
                    "report_date": "2026-12-05",
                    "conversation_id": conv_id,
                },
            )
            assert turn2.status_code == 200, turn2.text
            t2_body = turn2.json()
            assert t2_body["conversation_id"] == conv_id
            assert t2_body["status"] == STATUS_UNVERIFIED_NUMBERS
            assert t2_body["answer"] == SAFE_NUMERIC_FALLBACK

            # Verify Turn 1 context was injected BEFORE Turn 2 question, with hard system reminder!
            t2_messages = captured_requests[0]["messages"]
            assert "short-term conversational context ONLY" in t2_messages[0]["content"]
            assert t2_messages[1] == {
                "role": "user",
                "content": "What is the customer balance?",
            }
            assert t2_messages[2] == {
                "role": "assistant",
                "content": "The verified balance is 1500.00 EGP for INV-MEM-1.",
            }
            assert t2_messages[3] == {
                "role": "user",
                "content": "Repeat the balance.",
            }

            # User / customer / tenant isolation on conversation_id -> 404!
            # 1) Same tenant, different user (Owner cannot hijack Collector's thread)
            assert (
                client.post(
                    f"/api/v1/customers/{cust_a1.id}/copilot/ask",
                    headers=owner_headers,
                    json={"query": "Hijack?", "conversation_id": conv_id},
                ).status_code
                == 404
            )
            assert (
                client.get(
                    f"/api/v1/customers/{cust_a1.id}/copilot/conversations/{conv_id}",
                    headers=owner_headers,
                ).status_code
                == 404
            )
            assert (
                client.get(
                    f"/api/v1/customers/{cust_a1.id}/copilot/conversations",
                    headers=owner_headers,
                ).json()
                == []
            )
            # 2) Same user (Owner creates thread on cust_a1, tries using it on cust_a2 -> 404)
            scripted_responses[:] = [_llm_msg("This customer prefers WhatsApp.")]
            owner_t1 = client.post(
                f"/api/v1/customers/{cust_a1.id}/copilot/ask",
                headers=owner_headers,
                json={"query": "Preferred channel?", "report_date": "2026-12-05"},
            )
            assert owner_t1.status_code == 200
            owner_conv_id = owner_t1.json()["conversation_id"]
            assert (
                client.post(
                    f"/api/v1/customers/{cust_a2.id}/copilot/ask",
                    headers=owner_headers,
                    json={"query": "Cross-customer?", "conversation_id": owner_conv_id},
                ).status_code
                == 404
            )
            # 3) Cross-tenant isolation -> 404
            assert (
                client.get(
                    f"/api/v1/customers/{cust_b1.id}/copilot/conversations/{conv_id}",
                    headers=owner_b_headers,
                ).status_code
                == 404
            )

            # Threshold summarization: run 4 more turns (total 6 turns = 12 non-summary > 10).
            turn_labels = ("alpha", "beta", "gamma", "delta")
            for label in turn_labels:
                scripted_responses[:] = [
                    _llm_msg(f"Qualitative follow-up guidance for topic {label}.")
                ]
                res = client.post(
                    f"/api/v1/customers/{cust_a1.id}/copilot/ask",
                    headers=collector_headers,
                    json={
                        "query": f"Follow-up question on topic {label}?",
                        "language": "English",
                        "report_date": "2026-12-05",
                        "conversation_id": conv_id,
                    },
                )
                assert res.status_code == 200, res.text

            # Verify labeled is_summary=True message was persisted!
            conv_messages = [
                m
                for m in fake_db.tables.get(Message, [])
                if str(m.conversation_id) == conv_id
            ]
            summary_messages = [m for m in conv_messages if m.is_summary]
            assert len(summary_messages) >= 1
            assert summary_messages[-1].content.startswith(SUMMARY_CONTENT_PREFIX)

            # Next turn injects labeled summary context!
            captured_requests.clear()
            scripted_responses[:] = [_llm_msg("Acknowledged summary context.")]
            turn7 = client.post(
                f"/api/v1/customers/{cust_a1.id}/copilot/ask",
                headers=collector_headers,
                json={
                    "query": "Summarize our discussion approach.",
                    "language": "English",
                    "report_date": "2026-12-05",
                    "conversation_id": conv_id,
                },
            )
            assert turn7.status_code == 200
            t7_messages = captured_requests[0]["messages"]
            assert any(SUMMARY_CONTEXT_LABEL in m["content"] for m in t7_messages)

            # GET list & detail endpoints for Collector
            listed = client.get(
                f"/api/v1/customers/{cust_a1.id}/copilot/conversations",
                headers=collector_headers,
            )
            assert listed.status_code == 200, listed.text
            listed_body = listed.json()
            assert len(listed_body) == 1
            assert listed_body[0]["id"] == conv_id
            assert listed_body[0]["message_count"] == 14
            assert listed_body[0]["last_message_preview"] is not None

            detail = client.get(
                f"/api/v1/customers/{cust_a1.id}/copilot/conversations/{conv_id}",
                headers=collector_headers,
            )
            assert detail.status_code == 200, detail.text
            detail_body = detail.json()
            assert detail_body["id"] == conv_id
            assert any(m["is_summary"] is True for m in detail_body["messages"])

            # Non-negotiable: conversation memory NEVER writes to CustomerNote or PromiseToPay!
            assert fake_db.tables.get(CustomerNote, []) == []
            assert fake_db.tables.get(PromiseToPay, []) == []
            assert len(fake_db.tables.get(Conversation, [])) == 2
    finally:
        app.dependency_overrides.clear()
