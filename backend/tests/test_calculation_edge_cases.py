from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from auth.dependencies import (
    AuthenticatedUser,
    get_current_user,
    get_tenant_access,
)
from auth.permissions import Role
from configuration.schemas import TenantSettingsSchema
from core.receivables import InvoiceInput
from core.risk import PromiseInput as RiskPromiseInput
from core.risk import calculate_risk
from db.models import (
    AuditLog,
    Customer,
    CustomerNote,
    DraftVersion,
    Invoice,
    Payment,
    PromiseToPay,
    Recommendation,
    TenantSettings,
)
from main import app
from services.customer_memory import CustomerMemoryService
from services.data_import import preview_records, suggest_mapping
import services.domain_tools as domain_tools
import services.financial_loader as financial_loader
from services.financial_loader import (
    build_financial_data,
    derive_invoice_promises_as_of,
    tenant_today,
    to_calendar_date,
)
from services.priority import calculate_collection_queue
from services.tool_registry import ToolContext, ToolRegistry


class _InMemoryAccess:
    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id
        self.records: dict[type[object], list[object]] = {}

    def get(self, model: type[object], record_id: UUID) -> object | None:
        key_attr = "tenant_id" if model is TenantSettings else "id"
        for record in self.records.get(model, []):
            if (
                getattr(record, "tenant_id", self.tenant_id) == self.tenant_id
                and getattr(record, key_attr, None) == record_id
                and getattr(record, "deleted_at", None) is None
            ):
                return record
        return None

    def list(
        self,
        model: type[object],
        *conditions: object,
        limit: int | None = None,
        **_kwargs: object,
    ) -> list[object]:
        rows = [
            record
            for record in self.records.get(model, [])
            if getattr(record, "tenant_id", self.tenant_id) == self.tenant_id
            and getattr(record, "deleted_at", None) is None
        ]
        for condition in conditions:
            left = getattr(condition, "left", None)
            right = getattr(condition, "right", None)
            if left is None or right is None:
                continue
            field_name = getattr(left, "name", None)
            expected = getattr(right, "value", None)
            if field_name is None:
                continue
            operator_name = getattr(
                getattr(condition, "operator", None), "__name__", ""
            )
            if operator_name == "in_op" and isinstance(expected, (list, tuple, set)):
                rows = [r for r in rows if getattr(r, field_name, None) in expected]
            elif operator_name == "eq":
                rows = [r for r in rows if getattr(r, field_name, None) == expected]
        return rows[:limit] if limit is not None else rows

    def insert(self, model: type[object], values: dict[str, object]) -> object:
        record = SimpleNamespace(
            id=uuid4(),
            tenant_id=self.tenant_id,
            deleted_at=None,
            created_at=values.get("created_at") or datetime.now(timezone.utc),
            **{k: v for k, v in values.items() if k != "created_at"},
        )
        self.records.setdefault(model, []).append(record)
        return record

    def update(
        self, model: type[object], record_id: UUID, values: dict[str, object]
    ) -> bool:
        record = self.get(model, record_id)
        if record is None:
            return False
        for key, value in values.items():
            setattr(record, key, value)
        return True


# ---------------------------------------------------------------------------
# 1. Timezone normalization & tenant timezone configuration
# ---------------------------------------------------------------------------


def test_tenant_settings_validates_iana_timezone() -> None:
    default_settings = TenantSettingsSchema()
    assert default_settings.timezone == "UTC"

    cairo_settings = TenantSettingsSchema(timezone="Africa/Cairo")
    assert cairo_settings.timezone == "Africa/Cairo"

    with pytest.raises(ValidationError):
        TenantSettingsSchema(timezone="Mars/Olympus")
    with pytest.raises(ValidationError):
        TenantSettingsSchema(timezone="   ")


def test_aware_non_utc_timestamps_are_normalized_and_not_excluded_as_future() -> None:
    tenant_id = uuid4()
    customer_id = uuid4()
    invoice_id = uuid4()
    cairo = ZoneInfo("Africa/Cairo")

    # 2026-12-12 00:30 Cairo == 2026-12-11 22:30 UTC
    cairo_after_midnight = datetime(2026, 12, 12, 0, 30, tzinfo=cairo)
    assert to_calendar_date(cairo_after_midnight, "UTC") == date(2026, 12, 11)
    assert to_calendar_date(cairo_after_midnight, "Africa/Cairo") == date(2026, 12, 12)

    invoice = SimpleNamespace(
        id=invoice_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-TZ-1",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
        amount=Decimal("5000.00"),
        status="open",
    )
    promise = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=Decimal("5000.00"),
        promise_date=date(2026, 12, 15),
        status="pending",
        created_at=cairo_after_midnight,
        resolved_at=None,
    )

    # Under UTC report_date=2026-12-11, the promise created at 22:30Z must NOT be dropped.
    data = build_financial_data(
        invoices=[invoice],
        payments=[],
        promises=[promise],
        report_date=date(2026, 12, 11),
        grace_days=2,
        tz_name="UTC",
    )
    assert len(data.derived_promises) == 1
    assert data.derived_promises[0].status == "pending"

    # Risk engine must also normalize aware resolved_at to UTC (not local offset date).
    broken_promise = RiskPromiseInput(
        status="broken",
        promise_date=date(2026, 12, 9),
        resolved_at=cairo_after_midnight,  # 2026-12-11T22:30Z == deadline
    )
    risk = calculate_risk(
        invoices=[
            InvoiceInput(
                customer_id=str(customer_id),
                invoice_number="INV-TZ-1",
                invoice_date=date(2026, 11, 1),
                due_date=date(2026, 12, 1),
                amount=Decimal("5000.00"),
                status="open",
            )
        ],
        payments=[],
        promises=[broken_promise],
        report_date=date(2026, 12, 11),
    )
    broken_factor = next(f for f in risk.factors if f.factor == "broken_promises")
    assert broken_factor.points > 0


def test_tenant_today_respects_cairo_midnight_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            # 2026-12-11 22:30 UTC == 2026-12-12 00:30 Africa/Cairo
            base = datetime(2026, 12, 11, 22, 30, tzinfo=timezone.utc)
            return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

    monkeypatch.setattr(financial_loader, "datetime", _FixedDatetime)
    assert tenant_today(TenantSettingsSchema(timezone="UTC")) == date(2026, 12, 11)
    assert tenant_today(TenantSettingsSchema(timezone="Africa/Cairo")) == date(
        2026, 12, 12
    )


# ---------------------------------------------------------------------------
# 2. Multiple promises on the same invoice (prevent payment double-counting)
# ---------------------------------------------------------------------------


def test_same_day_followup_promise_does_not_double_count_prior_kept_payment() -> None:
    tenant_id = uuid4()
    customer_id = uuid4()
    invoice_id = uuid4()
    actor_id = uuid4()

    invoice = SimpleNamespace(
        id=invoice_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-MP-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 10, 31),
        amount=Decimal("10000.00"),
        status="open",
    )
    payment = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        amount=Decimal("5000.00"),
        payment_date=date(2026, 11, 5),
        method="bank_transfer",
    )
    promise_1 = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=Decimal("5000.00"),
        promise_date=date(2026, 11, 5),
        status="pending",
        source="ui",
        recorded_by=actor_id,
        created_at=datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc),
        resolved_at=None,
        deleted_at=None,
    )

    # Pure loader check with both promises present on 2026-11-05
    promise_2 = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=Decimal("5000.00"),
        promise_date=date(2026, 11, 15),
        status="pending",
        source="ui",
        recorded_by=actor_id,
        created_at=datetime(2026, 11, 5, 14, 0, tzinfo=timezone.utc),
        resolved_at=None,
        deleted_at=None,
    )
    data = build_financial_data(
        invoices=[invoice],
        payments=[payment],
        promises=[promise_1, promise_2],
        report_date=date(2026, 11, 5),
        grace_days=2,
    )
    by_id = {rec.promise.id: rec for rec in data.derived_promises}
    assert by_id[promise_1.id].status == "kept"
    assert by_id[promise_1.id].resolved_date == date(2026, 11, 5)
    assert by_id[promise_2.id].status == "pending"
    assert by_id[promise_2.id].resolved_date is None

    # CustomerMemoryService.create_promise on the same day must store Promise 2 as pending
    access = _InMemoryAccess(tenant_id)
    access.records[Invoice] = [invoice]
    access.records[Payment] = [payment]
    access.records[PromiseToPay] = [promise_1]
    service = CustomerMemoryService(access, db=SimpleNamespace())  # type: ignore[arg-type]

    created = service.create_promise(
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=Decimal("5000.00"),
        promise_date=date(2026, 11, 15),
        actor_id=actor_id,
        reference_date=date(2026, 11, 5),
    )
    assert created.status == "pending"
    assert created.resolved_at is None
    assert promise_1.status == "kept"

    views = service.list_promises(customer_id, reference_date=date(2026, 11, 5))
    view_by_id = {v.promise.id: v for v in views}
    assert view_by_id[promise_1.id].status == "kept"
    assert view_by_id[created.id].status == "pending"


def test_single_large_payment_can_satisfy_two_promises_using_leftover_amount() -> None:
    p1 = SimpleNamespace(
        id=uuid4(),
        promised_amount=Decimal("5000.00"),
        promise_date=date(2026, 11, 5),
        created_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
    )
    p2 = SimpleNamespace(
        id=uuid4(),
        promised_amount=Decimal("5000.00"),
        promise_date=date(2026, 11, 15),
        created_at=datetime(2026, 11, 5, tzinfo=timezone.utc),
    )
    payment = SimpleNamespace(
        amount=Decimal("10000.00"), payment_date=date(2026, 11, 5)
    )

    derived = derive_invoice_promises_as_of(
        promises=[p1, p2],
        payments=[payment],
        grace_days=2,
        reference_date=date(2026, 11, 5),
        invoice_date=date(2026, 10, 1),
    )
    assert derived[id(p1)] == ("kept", date(2026, 11, 5))
    assert derived[id(p2)] == ("kept", date(2026, 11, 5))


def test_retroactive_promise_after_broken_partial_payment_cannot_reuse_payment() -> (
    None
):
    # Promise 1 (10,000 due Nov 5, deadline Nov 7) gets partial 6,000 on Nov 3 -> broken.
    # Retroactive/imported Promise 2 (4,000 due Nov 15, created Nov 25) must NOT reuse the Nov 3 payment.
    p1 = SimpleNamespace(
        id=uuid4(),
        promised_amount=Decimal("10000.00"),
        promise_date=date(2026, 11, 5),
        created_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
    )
    p2 = SimpleNamespace(
        id=uuid4(),
        promised_amount=Decimal("4000.00"),
        promise_date=date(2026, 11, 15),
        created_at=datetime(2026, 11, 25, tzinfo=timezone.utc),
    )
    partial = SimpleNamespace(amount=Decimal("6000.00"), payment_date=date(2026, 11, 3))

    derived = derive_invoice_promises_as_of(
        promises=[p1, p2],
        payments=[partial],
        grace_days=2,
        reference_date=date(2026, 11, 25),
        invoice_date=date(2026, 10, 1),
    )
    assert derived[id(p1)] == ("broken", date(2026, 11, 7))
    assert derived[id(p2)] == ("broken", date(2026, 11, 17))


def test_domain_tool_get_customer_history_respects_promise_created_date(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid4()
    customer_id = uuid4()
    invoice_id = uuid4()
    actor_id = uuid4()
    access = _InMemoryAccess(tenant_id)
    invoice = SimpleNamespace(
        id=invoice_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-HIST-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 10, 31),
        amount=Decimal("10000.00"),
        status="open",
    )
    pre_payment = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        amount=Decimal("6000.00"),
        payment_date=date(2026, 11, 3),
        method="bank_transfer",
    )
    promise = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=Decimal("4000.00"),
        promise_date=date(2026, 11, 15),
        status="pending",
        source="ui",
        recorded_by=actor_id,
        created_at=datetime(2026, 11, 10, tzinfo=timezone.utc),
        resolved_at=None,
        deleted_at=None,
    )
    access.records[Invoice] = [invoice]
    access.records[Payment] = [pre_payment]
    access.records[PromiseToPay] = [promise]
    access.records[CustomerNote] = []

    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(id=customer_id, tier="regular", sales_rep=None),
    )

    user = AuthenticatedUser(actor_id, tenant_id, "Owner", "o@example.test", Role.OWNER)
    context = ToolContext(
        access=access,  # type: ignore[arg-type]
        user=user,
        agent_run_id=uuid4(),
    )
    registry = ToolRegistry()
    domain_tools.register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "get_customer_history",
            {"customer_id": str(customer_id), "report_date": "2026-11-20"},
            context,
            tool_call_id="hist-promise-cutoff",
        )
    )
    assert outcome.success is True
    assert outcome.result["promises"][0]["status"] == "broken"
    assert outcome.result["promises"][0]["resolved_at"] == "2026-11-17T00:00:00+00:00"
    assert len(outcome.result["broken_promises"]) == 1


# ---------------------------------------------------------------------------
# 3. Credit balance visibility (Customer Profile & Collection Queue)
# ---------------------------------------------------------------------------


def test_credit_balance_is_exposed_without_netting_outstanding() -> None:
    tenant_id = uuid4()
    user_id = uuid4()
    customer_id = uuid4()
    access = _InMemoryAccess(tenant_id)
    customer = SimpleNamespace(
        id=customer_id,
        tenant_id=tenant_id,
        name="Overpaid Co",
        tier="regular",
        preferred_channel="call",
        assigned_collector=None,
    )
    inv_overpaid = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-OVER-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 10, 31),
        amount=Decimal("20000.00"),
        paid_amount=Decimal("30000.00"),
        status="paid",
    )
    inv_overdue = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-DUE-2",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 11, 15),
        amount=Decimal("8000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    overpayment = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=inv_overpaid.id,
        amount=Decimal("30000.00"),
        payment_date=date(2026, 10, 20),
        method="bank_transfer",
    )
    access.records[Customer] = [customer]
    access.records[Invoice] = [inv_overpaid, inv_overdue]
    access.records[Payment] = [overpayment]
    access.records[PromiseToPay] = []
    access.records[CustomerNote] = []
    access.records[Recommendation] = []
    access.records[DraftVersion] = []
    access.records[TenantSettings] = [
        SimpleNamespace(
            tenant_id=tenant_id,
            settings=TenantSettingsSchema().model_dump(mode="json"),
        )
    ]

    # Queue item exposes credit_balance display-only without netting overdue_exposure
    queue = calculate_collection_queue(
        access,  # type: ignore[arg-type]
        [customer],  # type: ignore[list-item]
        date(2026, 11, 30),
    )
    assert len(queue) == 1
    assert queue[0].overdue_exposure == Decimal("8000.00")
    assert queue[0].credit_balance == Decimal("10000.00")

    # API endpoints expose credit_balance on customer invoices & queue
    owner = AuthenticatedUser(user_id, tenant_id, "Owner", "o@example.test", Role.OWNER)
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_tenant_access] = lambda: access
    try:
        client = TestClient(app)
        inv_resp = client.get(
            f"/api/v1/customers/{customer_id}/invoices?report_date=2026-11-30"
        )
        assert inv_resp.status_code == 200, inv_resp.text
        inv_body = inv_resp.json()
        assert inv_body["total_outstanding"] == "8000.00"
        assert inv_body["overdue_amount"] == "8000.00"
        assert inv_body["total_credit_balance"] == "10000.00"
        by_num = {row["invoice_number"]: row for row in inv_body["invoices"]}
        assert by_num["INV-OVER-1"]["credit_balance"] == "10000.00"
        assert by_num["INV-DUE-2"]["credit_balance"] == "0"

        queue_resp = client.get("/api/v1/collection/queue?report_date=2026-11-30")
        assert queue_resp.status_code == 200, queue_resp.text
        queue_body = queue_resp.json()
        assert queue_body["items"][0]["overdue_exposure"] == "8000.00"
        assert queue_body["items"][0]["credit_balance"] == "10000.00"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 4. Cancelled / Credit notes rejection & paid-without-payment warning
# ---------------------------------------------------------------------------


def test_import_rejects_cancelled_and_negative_credit_notes_and_warns_paid_without_payment() -> (
    None
):
    headers = ["Client", "Ref", "Issued", "Due Date", "Amount", "Status"]
    mapping = suggest_mapping(headers)
    rows = [
        dict(
            zip(
                headers,
                ["Acme", "INV-CANC", "2026-01-01", "2026-02-01", "1000", "cancelled"],
            )
        ),
        dict(
            zip(headers, ["Acme", "CN-NEG", "2026-01-01", "2026-02-01", "-500", "open"])
        ),
        dict(
            zip(
                headers,
                ["Acme", "INV-PAID-NOPAY", "2026-01-01", "2026-02-01", "2500", "paid"],
            )
        ),
    ]
    preview = preview_records(headers, rows, mapping, date(2026, 3, 1))
    assert preview["error_rows"] == 2
    assert preview["valid_rows"] == 1
    assert preview["summary"]["invoices"] == 1
    assert preview["summary"]["outstanding_balance"] == "2500"
    assert any(
        w["field"] == "status" and "INV-PAID-NOPAY" in w["reason"]
        for w in preview["warnings"]
    )


# ---------------------------------------------------------------------------
# 5. Portfolio KPI tool DSO uses exact opening AR (matching Executive Dashboard)
# ---------------------------------------------------------------------------


def test_get_portfolio_kpis_computes_exact_opening_ar_for_dso() -> None:
    tenant_id = uuid4()
    customer_id = uuid4()
    user_id = uuid4()
    access = _InMemoryAccess(tenant_id)
    # Prior-period open invoice (100,000) + November invoice (100,000),
    # prior invoice settled in November so Opening AR = 100,000, Closing AR = 100,000,
    # November credit sales = 100,000, window = 30 days -> exact DSO = 30.
    inv_oct = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-OCT",
        invoice_date=date(2026, 10, 15),
        due_date=date(2026, 11, 14),
        amount=Decimal("100000.00"),
        status="open",
    )
    inv_nov = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-NOV",
        invoice_date=date(2026, 11, 10),
        due_date=date(2026, 12, 10),
        amount=Decimal("100000.00"),
        status="open",
    )
    pay_oct = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=inv_oct.id,
        amount=Decimal("100000.00"),
        payment_date=date(2026, 11, 20),
        method="bank_transfer",
    )
    access.records[Invoice] = [inv_oct, inv_nov]
    access.records[Payment] = [pay_oct]
    access.records[PromiseToPay] = []

    owner = AuthenticatedUser(user_id, tenant_id, "Owner", "o@example.test", Role.OWNER)
    context = ToolContext(
        access=access,  # type: ignore[arg-type]
        user=owner,
        agent_run_id=uuid4(),
    )
    registry = ToolRegistry()
    domain_tools.register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "get_portfolio_kpis",
            {"window_days": 30, "as_of": "2026-11-30"},
            context,
            tool_call_id="kpi-exact-opening-ar",
        )
    )
    assert outcome.success is True
    assert outcome.result["dso"]["opening_ar_assumed"] is False
    assert Decimal(outcome.result["dso"]["average_ar"]) == Decimal("100000.00")
    assert Decimal(outcome.result["dso"]["value"]) == Decimal("30")


# ---------------------------------------------------------------------------
# 6. Import confirm writes append-only AuditLog entry (no PII)
# ---------------------------------------------------------------------------


def test_import_confirm_records_audit_log_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from contextlib import contextmanager
    from io import BytesIO

    from fastapi import UploadFile

    from api.v1.imports import confirm_import, create_import_preview

    monkeypatch.setenv(
        "APP_SECRET_KEY", "test-import-audit-secret-key-at-least-32-bytes"
    )
    tenant_id = uuid4()
    user_id = uuid4()
    user = AuthenticatedUser(
        user_id, tenant_id, "Import Owner", "owner@example.test", Role.OWNER
    )
    access = _InMemoryAccess(tenant_id)

    class _FakeSession:
        def __init__(self) -> None:
            self.commits = 0
            self.rollbacks = 0

        def scalar(self, _stmt):
            return SimpleNamespace(id=tenant_id)

        @contextmanager
        def begin_nested(self):
            yield

        def commit(self) -> None:
            self.commits += 1

        def rollback(self) -> None:
            self.rollbacks += 1

    session = _FakeSession()
    csv_body = (
        "customer_name,invoice_number,invoice_date,due_date,invoice_amount,paid_amount,payment_date\n"
        "Audit Customer,INV-AUD-1,2026-10-01,2026-10-31,5000.00,1000.00,2026-10-15\n"
    )
    upload = UploadFile(filename="audit.csv", file=BytesIO(csv_body.encode("utf-8")))
    preview = asyncio.run(
        create_import_preview(
            upload,
            date(2026, 11, 1),
            user,
            "",
            None,
            "",
            access,  # type: ignore[arg-type]
        )
    )
    result = confirm_import(
        preview["preview_token"],
        "[]",
        "[]",
        user,
        access,  # type: ignore[arg-type]
        session,  # type: ignore[arg-type]
    )
    assert session.commits == 1
    assert result["customers_created"] == 1
    assert result["invoices_created"] == 1
    assert result["payments_created"] == 1

    audits = access.list(AuditLog)
    assert len(audits) == 1
    entry = audits[0]
    assert entry.user_id == user_id
    assert entry.action == "data_import.confirm"
    assert entry.entity_type == "data_import"
    assert entry.entity_id == str(tenant_id)
    assert entry.before is None
    assert entry.after == {
        "report_date": "2026-11-01",
        "customers_created": 1,
        "invoices_created": 1,
        "payments_created": 1,
        "rows_skipped": 0,
        "payment_rows_skipped": 0,
    }
    assert "Audit Customer" not in str(entry.after)
