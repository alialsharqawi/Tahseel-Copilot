from __future__ import annotations

import os
import subprocess
import sys
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from api.v1.schemas import CollectionQueueItemResponse, CollectionQueueResponse
from auth.dependencies import AuthenticatedUser, get_current_user, get_tenant_access
from auth.permissions import Role
from configuration.schemas import TenantSettingsSchema
from core.forecast import (
    PromiseInput as ForecastPromiseInput,
    _payment_probability,
    calculate_forecast,
)
from core.receivables import InvoiceInput, PaymentInput
from core.risk import RiskScoringSettings, _decimal_text, calculate_risk
from db.models import (
    AuditLog,
    Customer,
    CustomerNote,
    DraftVersion,
    Invoice,
    Payment,
    PromiseToPay,
    Recommendation,
    RiskScore,
    TenantSettings,
)
from db.session import get_db
from main import app
from services.customer_memory import (
    CustomerMemoryAmbiguityError,
    CustomerMemoryService,
)
from services.embeddings import get_embedding_service
from services.financial_loader import (
    calculate_opening_ar,
    derive_promise_status_as_of,
    load_financial_data,
)
from services.health_report import calculate_health_report
from services.priority import calculate_collection_queue
from services.risk import calculate_customer_risk_from_records
from tests.test_auth_and_roles import (
    TEST_SECRET,
    TEST_VECTOR,
    InMemorySession,
    _add_dashboard_invoice,
    _add_dashboard_payment,
    _add_forecast_promise,
    _dashboard_params,
    _login_headers,
    _seed_two_tenants,
)


@pytest.fixture
def auth_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_SECRET_KEY", TEST_SECRET)
    monkeypatch.setenv("ACCESS_TOKEN_TTL_MINUTES", "30")
    db = InMemorySession()

    class _StubEmbeddings:
        def embed_passages(self, passages: list[str]) -> list[list[float]]:
            return [list(TEST_VECTOR) for _ in passages]

    def _override_db():
        yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, _override_db)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_embedding_service,
        lambda: _StubEmbeddings(),
    )
    with TestClient(app) as test_client:
        yield test_client, db
    app.dependency_overrides.clear()


BACKEND_DIR = Path(__file__).resolve().parents[1]


def _at(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=timezone.utc)


class CountingAccessStub:
    """In-memory TenantScopedDataAccess double that records query counts and filters."""

    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id
        self.records: dict[type[object], list[object]] = {}
        self.queries: list[tuple[str, type[object], int]] = []

    def get(self, model: type[object], record_id: UUID) -> object | None:
        self.queries.append(("get", model, 1))
        return next(
            (
                record
                for record in self.records.get(model, [])
                if getattr(record, "id", getattr(record, "tenant_id", None))
                == record_id
                and getattr(record, "tenant_id", None) == self.tenant_id
            ),
            None,
        )

    def list(
        self,
        model: type[object],
        *conditions: object,
        limit: int | None = None,
    ) -> list[object]:
        self.queries.append(("list", model, len(conditions)))
        records = [
            record
            for record in self.records.get(model, [])
            if getattr(record, "tenant_id", None) == self.tenant_id
        ]
        for condition in conditions:
            field_name = condition.left.key
            expected = condition.right.value
            if condition.operator.__name__ == "in_op":
                records = [
                    record
                    for record in records
                    if getattr(record, field_name) in expected
                ]
            else:
                records = [
                    record
                    for record in records
                    if getattr(record, field_name) == expected
                ]
        return records[:limit] if limit is not None else records

    def update(
        self,
        model: type[object],
        record_id: UUID,
        values: dict[str, object],
    ) -> bool:
        record = self.get(model, record_id)
        if record is None:
            return False
        for key, value in values.items():
            setattr(record, key, value)
        return True

    def insert(self, model: type[object], values: dict[str, object]) -> object:
        payload: dict[str, object] = {
            "id": uuid4(),
            "tenant_id": self.tenant_id,
            "created_at": datetime.now(timezone.utc),
            "deleted_at": None,
            **values,
        }
        record = SimpleNamespace(**payload)
        self.records.setdefault(model, []).append(record)
        return record


def _build_multi_customer_access(
    customer_count: int,
    report_date: date,
) -> tuple[CountingAccessStub, list[object]]:
    tenant_id = uuid4()
    access = CountingAccessStub(tenant_id)
    access.records[TenantSettings] = [
        SimpleNamespace(
            id=tenant_id,
            tenant_id=tenant_id,
            settings=TenantSettingsSchema().model_dump(mode="json"),
        )
    ]
    customers = []
    invoices = []
    payments = []
    promises = []
    notes = []
    recommendations = []
    drafts = []

    for idx in range(customer_count):
        cid = uuid4()
        customers.append(
            SimpleNamespace(
                id=cid,
                tenant_id=tenant_id,
                name=f"Customer {idx:03d}",
                tier="regular",
                preferred_channel="email",
                assigned_collector=None,
            )
        )
        inv_id = uuid4()
        invoices.append(
            SimpleNamespace(
                id=inv_id,
                tenant_id=tenant_id,
                customer_id=cid,
                invoice_number=f"INV-{idx:03d}",
                invoice_date=report_date - timedelta(days=60),
                due_date=report_date - timedelta(days=20),
                amount=Decimal("500.00"),
                paid_amount=Decimal("0.00"),
                status="open",
            )
        )
        payments.append(
            SimpleNamespace(
                id=uuid4(),
                tenant_id=tenant_id,
                customer_id=cid,
                invoice_id=inv_id,
                amount=Decimal("100.00"),
                payment_date=report_date - timedelta(days=10),
                method="bank_transfer",
            )
        )
        promises.append(
            SimpleNamespace(
                id=uuid4(),
                tenant_id=tenant_id,
                customer_id=cid,
                invoice_id=inv_id,
                promised_amount=Decimal("200.00"),
                promise_date=report_date - timedelta(days=5),
                status="pending",
                created_at=_at(report_date - timedelta(days=8)),
                resolved_at=None,
                deleted_at=None,
            )
        )
        notes.append(
            SimpleNamespace(
                id=uuid4(),
                tenant_id=tenant_id,
                customer_id=cid,
                note_type="collector",
                created_at=_at(report_date - timedelta(days=2)),
                deleted_at=None,
            )
        )
        rec_id = uuid4()
        recommendations.append(
            SimpleNamespace(
                id=rec_id,
                tenant_id=tenant_id,
                customer_id=cid,
                action="EMAIL",
                status="approved",
                decided_at=_at(report_date - timedelta(days=1)),
            )
        )
        drafts.append(
            SimpleNamespace(
                id=uuid4(),
                tenant_id=tenant_id,
                recommendation_id=rec_id,
                created_at=_at(report_date - timedelta(days=1)),
            )
        )

    access.records[Customer] = customers
    access.records[Invoice] = invoices
    access.records[Payment] = payments
    access.records[PromiseToPay] = promises
    access.records[CustomerNote] = notes
    access.records[Recommendation] = recommendations
    access.records[DraftVersion] = drafts
    return access, customers


def test_collection_queue_and_health_report_query_counts_are_o_of_1() -> None:
    report_date = date(2026, 12, 6)

    access_1, customers_1 = _build_multi_customer_access(1, report_date)
    queue_1 = calculate_collection_queue(access_1, customers_1, report_date)
    assert len(queue_1) == 1
    q_count_1 = len(access_1.queries)

    access_20, customers_20 = _build_multi_customer_access(20, report_date)
    queue_20 = calculate_collection_queue(access_20, customers_20, report_date)
    assert len(queue_20) == 20
    q_count_20 = len(access_20.queries)

    # Constant query count regardless of customer count (no 5N query storm!)
    assert q_count_1 == q_count_20
    assert q_count_20 <= 8
    # DraftVersion query MUST be filtered by recommendation_id.in_(...)
    draft_queries = [q for q in access_20.queries if q[1] is DraftVersion]
    assert len(draft_queries) == 1
    assert draft_queries[0][2] == 1

    # Health report also stays O(1) and does NOT reload everything for queue
    hr_access_1, _ = _build_multi_customer_access(1, report_date)
    hr_1 = calculate_health_report(hr_access_1, report_date)
    assert hr_1.data_state == "available"
    hr_q_1 = len(hr_access_1.queries)

    hr_access_20, _ = _build_multi_customer_access(20, report_date)
    hr_20 = calculate_health_report(hr_access_20, report_date)
    assert hr_20.data_state == "available"
    assert sum(hr_20.risk_distribution.values()) == 20
    hr_q_20 = len(hr_access_20.queries)

    assert hr_q_1 == hr_q_20
    assert hr_q_20 <= 9
    # Invoice, Payment, PromiseToPay are each queried exactly ONCE across health_report + queue
    for model in (Invoice, Payment, PromiseToPay):
        assert sum(1 for q in hr_access_20.queries if q[1] is model) == 1


def test_post_promise_payment_rule_and_legacy_fallback() -> None:
    invoice_date = date(2026, 10, 1)
    # Pre-promise payment on Nov 1 MUST NOT count toward a promise created Nov 15
    pre_payment = SimpleNamespace(
        payment_date=date(2026, 11, 1), amount=Decimal("500.00")
    )
    status_normal, resolved_normal = derive_promise_status_as_of(
        promised_amount=Decimal("200.00"),
        promise_date=date(2026, 11, 20),
        payments=[pre_payment],
        grace_days=2,
        reference_date=date(2026, 11, 25),
        promise_created_date=date(2026, 11, 15),
        invoice_date=invoice_date,
    )
    assert status_normal == "broken"
    assert resolved_normal == date(2026, 11, 22)

    # Post-promise payment on Nov 18 DOES count
    post_payment = SimpleNamespace(
        payment_date=date(2026, 11, 18), amount=Decimal("200.00")
    )
    status_kept, resolved_kept = derive_promise_status_as_of(
        promised_amount=Decimal("200.00"),
        promise_date=date(2026, 11, 20),
        payments=[pre_payment, post_payment],
        grace_days=2,
        reference_date=date(2026, 11, 25),
        promise_created_date=date(2026, 11, 15),
        invoice_date=invoice_date,
    )
    assert status_kept == "kept"
    assert resolved_kept == date(2026, 11, 18)

    # Payment AFTER reference_date is ignored as of reference_date
    status_before_pay, resolved_before_pay = derive_promise_status_as_of(
        promised_amount=Decimal("200.00"),
        promise_date=date(2026, 11, 20),
        payments=[post_payment],
        grace_days=2,
        reference_date=date(2026, 11, 17),
        promise_created_date=date(2026, 11, 15),
        invoice_date=invoice_date,
    )
    assert status_before_pay == "pending"
    assert resolved_before_pay is None

    # Legacy/imported promise (created_at > promise_date) falls back to invoice_date
    status_legacy, resolved_legacy = derive_promise_status_as_of(
        promised_amount=Decimal("200.00"),
        promise_date=date(2026, 11, 5),
        payments=[pre_payment],
        grace_days=2,
        reference_date=date(2026, 11, 25),
        promise_created_date=date(2026, 11, 20),
        invoice_date=invoice_date,
    )
    assert status_legacy == "kept"
    assert resolved_legacy == date(2026, 11, 1)


def test_derived_broken_promise_feeds_both_risk_and_forecast() -> None:
    report_date = date(2026, 12, 6)
    tenant_id = uuid4()
    customer_id = uuid4()
    inv_id = uuid4()

    invoice = SimpleNamespace(
        id=inv_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-STALE-PROMISE",
        invoice_date=date(2026, 9, 1),
        due_date=date(2026, 10, 1),
        amount=Decimal("1000.00"),
        status="open",
    )
    # Stale DB promise: still says status="pending", resolved_at=None,
    # even though promise_date + 2 days (Nov 12) has long passed!
    stale_promise = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=inv_id,
        promised_amount=Decimal("500.00"),
        promise_date=date(2026, 11, 10),
        status="pending",
        created_at=_at(date(2026, 11, 1)),
        resolved_at=None,
        deleted_at=None,
    )

    risk = calculate_customer_risk_from_records(
        customer_id=customer_id,
        invoices=[invoice],
        payments=[],
        promises=[stale_promise],
        report_date=report_date,
        settings=TenantSettingsSchema(),
    )
    broken_factor = next(f for f in risk.factors if f.factor == "broken_promises")
    assert broken_factor.points == 8
    assert "1 broken promises" in broken_factor.detail

    access = CountingAccessStub(tenant_id)
    access.records[Invoice] = [invoice]
    access.records[Payment] = []
    access.records[PromiseToPay] = [stale_promise]
    loaded = load_financial_data(access, report_date, grace_days=2)
    assert len(loaded.forecast_promise_inputs) == 1
    assert loaded.forecast_promise_inputs[0].status == "broken"
    assert loaded.forecast_promise_inputs[0].resolved_at == date(2026, 11, 12)


def test_over_90_cohort_fallback_fixes_365_day_cliff_and_caps_confidence() -> None:
    as_of = date(2026, 12, 6)
    # Target invoice is 340 days overdue -> exact age-aligned + 30d window cannot exist in 365d lookback!
    target = InvoiceInput(
        customer_id="cust-target",
        invoice_number="VERY-OLD",
        invoice_date=as_of - timedelta(days=370),
        due_date=as_of - timedelta(days=340),
        amount=Decimal("1000.00"),
        status="open",
    )
    # 35 historic invoices unpaid at 91 days overdue, 14 of which settle within 30 days after day 91
    historic_invoices = []
    historic_payments = []
    for i in range(35):
        due = as_of - timedelta(days=200 + i)
        num = f"HIST-O90-{i}"
        historic_invoices.append(
            InvoiceInput(
                customer_id=f"cust-{i}",
                invoice_number=num,
                invoice_date=due - timedelta(days=30),
                due_date=due,
                amount=Decimal("100.00"),
                status="open",
            )
        )
        if i < 14:
            # Settled within 30 days after day 91 (day 105)
            historic_payments.append(
                PaymentInput(
                    customer_id=f"cust-{i}",
                    invoice_number=num,
                    payment_date=due + timedelta(days=105),
                    amount=Decimal("100.00"),
                )
            )
        else:
            # Settled at day 140 (outside 30d window from day 91, but settled before as_of)
            historic_payments.append(
                PaymentInput(
                    customer_id=f"cust-{i}",
                    invoice_number=num,
                    payment_date=due + timedelta(days=140),
                    amount=Decimal("100.00"),
                )
            )

    # 35 other historic invoices + target itself (unpaid at day 91+30 = 219d ago) = 36 outcomes;
    # 14 settled within 30d after day 91 -> 14/36 = 7/18 -> 388.888...
    result = calculate_forecast(
        invoices=[target, *historic_invoices],
        payments=historic_payments,
        promises=[],
        as_of=as_of,
        window_days=30,
    )
    assert result.availability == "available"
    assert abs(
        result.expected - Decimal("1000.00") * Decimal(14) / Decimal(36)
    ) < Decimal("0.0001")
    assert result.low is not None and result.high is not None
    assert result.low <= result.expected <= result.high
    # Confidence MUST be capped at "low" whenever Over 90 cohort fallback is used
    assert result.confidence == "low"

    # With only 19 total cohort outcomes (18 other historic + 1 target < 20), MUST return unavailable
    result_insufficient = calculate_forecast(
        invoices=[target, *historic_invoices[:18]],
        payments=[
            p
            for p in historic_payments
            if p.invoice_number in {f"HIST-O90-{i}" for i in range(18)}
        ],
        promises=[],
        as_of=as_of,
        window_days=30,
    )
    assert result_insufficient.availability == "unavailable"
    assert result_insufficient.unavailable_reason == "insufficient_history"


def test_disputed_historic_invoices_excluded_from_payment_probability() -> None:
    as_of = date(2026, 6, 1)
    target = InvoiceInput(
        customer_id="cust-1",
        invoice_number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
        status="open",
    )
    # 5 open paid invoices + 5 disputed unpaid invoices
    historic_open = [
        InvoiceInput(
            customer_id="cust-1",
            invoice_number=f"OPEN-{i}",
            invoice_date=as_of - timedelta(days=300),
            due_date=as_of - timedelta(days=250 - i),
            amount=Decimal("100.00"),
            status="open",
        )
        for i in range(5)
    ]
    historic_disputed = [
        InvoiceInput(
            customer_id="cust-1",
            invoice_number=f"DISP-{i}",
            invoice_date=as_of - timedelta(days=300),
            due_date=as_of - timedelta(days=240 - i),
            amount=Decimal("100.00"),
            status="disputed",
        )
        for i in range(5)
    ]
    payments = [
        PaymentInput(
            customer_id="cust-1",
            invoice_number=inv.invoice_number,
            payment_date=inv.due_date + (as_of - target.due_date) + timedelta(days=3),
            amount=Decimal("100.00"),
        )
        for inv in historic_open
    ]
    estimate = _payment_probability(
        target_invoice=target,
        invoices=[target, *historic_open, *historic_disputed],
        payments=payments,
        as_of=as_of,
        window_days=7,
        customer_id="cust-1",
    )
    assert estimate is not None
    assert estimate.outcomes == 5
    assert estimate.successes == 5
    assert estimate.point == Decimal("1")


def test_post_window_promise_leaves_zero_unpromised_in_7d_and_forecasts_in_30d() -> (
    None
):
    as_of = date(2026, 6, 1)
    target = InvoiceInput(
        customer_id="cust-1",
        invoice_number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("500.00"),
        status="open",
    )
    historic = [
        InvoiceInput(
            customer_id="cust-1",
            invoice_number=f"HIST-{i}",
            invoice_date=as_of - timedelta(days=300),
            due_date=as_of - timedelta(days=250 - i),
            amount=Decimal("100.00"),
            status="open",
        )
        for i in range(5)
    ]
    payments = [
        PaymentInput(
            customer_id="cust-1",
            invoice_number=inv.invoice_number,
            payment_date=inv.due_date + (as_of - target.due_date) + timedelta(days=3),
            amount=Decimal("100.00"),
        )
        for inv in historic
    ]
    day_15_promise = ForecastPromiseInput(
        customer_id="cust-1",
        invoice_number="TARGET",
        promised_amount=Decimal("500.00"),
        promise_date=as_of + timedelta(days=15),
        status="pending",
        resolved_at=None,
    )

    f7 = calculate_forecast(
        invoices=[target, *historic],
        payments=payments,
        promises=[day_15_promise],
        as_of=as_of,
        window_days=7,
    )
    f30 = calculate_forecast(
        invoices=[target, *historic],
        payments=payments,
        promises=[day_15_promise],
        as_of=as_of,
        window_days=30,
    )
    assert f7.availability == "available"
    assert f7.expected == Decimal("0")
    assert f30.availability == "available"
    assert f30.expected == Decimal("500.00")


def test_executive_dashboard_real_high_risk_exposure_true_opening_ar_and_independent_windows(
    auth_env: tuple[TestClient, InMemorySession],
) -> None:
    client, fake_db = auth_env
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    # Opening invoice before period_start (2026-03-01): 1000 open on Feb 28
    # Plus 70 days overdue -> HIGH risk (30 overdue + 10 limited history + 20 no recent = 60 -> add 1 broken promise -> 68 HIGH!)
    old_inv = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="A-HIGH-001",
        invoice_date=date(2025, 12, 1),
        due_date=date(2026, 1, 1),
        amount=Decimal("1000.00"),
    )
    _add_forecast_promise(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_id=old_inv.id,
        recorded_by=data["owner_a"].id,
        promised_amount=Decimal("1000.00"),
        promise_date=date(2026, 2, 1),
        created_at=_at(date(2026, 1, 20)),
    )
    # In-period credit sales invoice for cust_a2 (current -> LOW risk)
    _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a2"].id,
        invoice_number="A-CURRENT-001",
        invoice_date=date(2026, 3, 10),
        due_date=date(2026, 4, 10),
        amount=Decimal("500.00"),
    )

    response = client.get(
        "/api/v1/dashboard/executive",
        params=_dashboard_params(
            report_date="2026-03-31",
            period_start="2026-03-01",
            period_end="2026-03-31",
        ),
        headers=owner_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()

    # True opening AR = 1000, closing AR = 1500, average AR = 1250, credit_sales = 500, days = 31
    # DSO = (1250 / 500) * 31 = 77.5
    assert body["kpis"]["dso"]["opening_ar_assumed"] is False
    assert Decimal(body["kpis"]["dso"]["value"]) == Decimal("77.5")

    # High-Risk Exposure: cust_a1 is HIGH (score 68, exposure 1000), cust_a2 is LOW (score 10, exposure 500)
    assert body["kpis"]["high_risk_exposure"] == {
        "availability": "available",
        "value": "1000.00",
        "reason": None,
    }
    assert body["risk_distribution"] == {
        "low": {"count": 1, "exposure": "500.00"},
        "medium": {"count": 0, "exposure": "0"},
        "high": {"count": 1, "exposure": "1000.00"},
        "critical": {"count": 0, "exposure": "0"},
    }


def test_dashboard_independent_forecast_windows_available_when_only_7d_succeeds(
    auth_env: tuple[TestClient, InMemorySession],
) -> None:
    client, fake_db = auth_env
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    report_date = date(2026, 6, 1)

    # Target invoice 350 days overdue? No, use 17 days overdue with 5 historic invoices whose
    # aligned_date + 7 <= report_date, while aligned_date + 30 > report_date!
    # elapsed = 17 days. Choose historic due_date = report_date - 35 days -> aligned = report_date - 18 days.
    # aligned + 7 = report_date - 11 <= report_date (eligible for 7d!)
    # aligned + 30 = report_date + 12 > report_date (NOT eligible for 30d!)
    _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="TARGET-IND",
        invoice_date=date(2026, 5, 1),
        due_date=report_date - timedelta(days=17),
        amount=Decimal("200.00"),
    )
    for i in range(5):
        due = report_date - timedelta(days=35 + i)
        hist = _add_dashboard_invoice(
            fake_db,
            tenant_id=data["tenant_a"].id,
            customer_id=data["cust_a1"].id,
            invoice_number=f"HIST-IND-{i}",
            invoice_date=due - timedelta(days=30),
            due_date=due,
            amount=Decimal("100.00"),
        )
        _add_dashboard_payment(
            fake_db,
            tenant_id=data["tenant_a"].id,
            customer_id=data["cust_a1"].id,
            invoice_id=hist.id,
            payment_date=due + timedelta(days=20),
            amount=Decimal("100.00"),
        )

    response = client.get(
        "/api/v1/dashboard/executive",
        params=_dashboard_params(
            report_date="2026-06-01",
            period_start="2026-05-01",
            period_end="2026-06-01",
        ),
        headers=owner_headers,
    )
    assert response.status_code == 200, response.text
    ec = response.json()["expected_cash"]
    assert ec["next_7_days"]["availability"] == "available"
    assert ec["next_30_days"]["availability"] == "unavailable"
    assert Decimal(ec["next_30_days"]["unforecasted_amount"]) == Decimal("200.00")
    assert ec["availability"] == "available"
    assert ec["reason"] is None


def test_risk_decimal_rounding_and_collector_live_risk_and_max_points(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _decimal_text(Decimal("10") / Decimal("3")) == "3.3"
    assert _decimal_text(Decimal("2") / Decimal("3")) == "0.7"
    assert _decimal_text(Decimal("80.00")) == "80"
    assert _decimal_text(Decimal("0.0")) == "0"

    report_date = date(2026, 11, 30)
    res = calculate_risk(
        invoices=[
            InvoiceInput(
                "c1",
                f"P-{i}",
                report_date - timedelta(days=100),
                report_date - timedelta(days=60),
                Decimal("100"),
                "open",
            )
            for i in range(3)
        ],
        payments=[
            PaymentInput(
                "c1", "P-0", report_date - timedelta(days=50), Decimal("100")
            ),  # 10d late
            PaymentInput(
                "c1", "P-1", report_date - timedelta(days=50), Decimal("100")
            ),  # 10d late
            PaymentInput(
                "c1", "P-2", report_date - timedelta(days=49), Decimal("100")
            ),  # 11d late -> avg 10.333... -> "10.3"
        ],
        promises=[],
        report_date=report_date,
        settings=RiskScoringSettings(),
    )
    hist_detail = next(f.detail for f in res.factors if f.factor == "historical_delay")
    assert "10.3 days" in hist_detail
    assert "10.333" not in hist_detail

    # Collector can view live risk when no saved RiskScore exists, with max_points populated
    tenant_id = uuid4()
    collector_id = uuid4()
    customer_id = uuid4()
    access = CountingAccessStub(tenant_id)
    access.records[Customer] = [
        SimpleNamespace(
            id=customer_id,
            tenant_id=tenant_id,
            assigned_collector=collector_id,
        )
    ]
    access.records[TenantSettings] = [
        SimpleNamespace(
            id=tenant_id,
            tenant_id=tenant_id,
            settings=TenantSettingsSchema().model_dump(mode="json"),
        )
    ]
    access.records[Invoice] = [
        SimpleNamespace(
            id=uuid4(),
            tenant_id=tenant_id,
            customer_id=customer_id,
            invoice_number="INV-LIVE",
            invoice_date=date(2026, 9, 1),
            due_date=date(2026, 10, 1),
            amount=Decimal("250.00"),
            status="open",
        )
    ]
    access.records[Payment] = []
    access.records[PromiseToPay] = []
    access.records[RiskScore] = []

    collector_user = AuthenticatedUser(
        id=collector_id,
        tenant_id=tenant_id,
        name="Collector One",
        email="collector@example.test",
        role=Role.COLLECTOR,
    )
    monkeypatch.setitem(
        app.dependency_overrides, get_current_user, lambda: collector_user
    )
    monkeypatch.setitem(app.dependency_overrides, get_tenant_access, lambda: access)
    try:
        with TestClient(app) as client:
            live_resp = client.get(
                f"/api/v1/customers/{customer_id}/risk",
                params={"report_date": "2026-11-30"},
            )
            assert live_resp.status_code == 200, live_resp.text
            body = live_resp.json()
            assert body["id"] is None
            assert body["is_live"] is True
            assert body["score"] == 60
            max_points_by_factor = {
                f["factor"]: f["max_points"] for f in body["factors"]
            }
            assert max_points_by_factor == {
                "days_overdue": 30,
                "historical_delay": 25,
                "broken_promises": 25,
                "recent_behavior": 20,
            }

            # Insert a stale saved RiskScore (score=5), verify default GET returns saved,
            # while ?live=true computes live score=60!
            access.records[RiskScore].append(
                SimpleNamespace(
                    id=uuid4(),
                    tenant_id=tenant_id,
                    customer_id=customer_id,
                    score=5,
                    level="LOW",
                    factors={
                        "days_overdue": {"points": 5, "detail": "saved"},
                    },
                    calculated_at=datetime.now(timezone.utc),
                )
            )
            saved_resp = client.get(f"/api/v1/customers/{customer_id}/risk")
            assert saved_resp.status_code == 200
            assert saved_resp.json()["score"] == 5
            assert saved_resp.json()["is_live"] is False

            forced_live = client.get(
                f"/api/v1/customers/{customer_id}/risk",
                params={"live": "true", "report_date": "2026-11-30"},
            )
            assert forced_live.status_code == 200
            assert forced_live.json()["score"] == 60
            assert forced_live.json()["is_live"] is True
    finally:
        app.dependency_overrides.clear()


def test_promise_lifecycle_allows_new_promise_after_broken_and_filters_by_report_date() -> (
    None
):
    tenant_id = uuid4()
    customer_id = uuid4()
    invoice_id = uuid4()
    actor_id = uuid4()
    access = CountingAccessStub(tenant_id)
    access.records[TenantSettings] = [
        SimpleNamespace(
            id=tenant_id,
            tenant_id=tenant_id,
            settings={"promise_grace_days": 2},
        )
    ]
    invoice = SimpleNamespace(
        id=invoice_id,
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-P1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 1),
        amount=Decimal("1000.00"),
        status="open",
    )
    access.records[Invoice] = [invoice]
    access.records[Payment] = []
    # Existing promise in DB is still marked status="pending", but deadline (Nov 12) has passed!
    old_promise = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=Decimal("500.00"),
        promise_date=date(2026, 11, 10),
        status="pending",
        source="ui",
        recorded_by=actor_id,
        created_at=_at(date(2026, 11, 5)),
        resolved_at=None,
        deleted_at=None,
    )
    access.records[PromiseToPay] = [old_promise]

    service = CustomerMemoryService(access, object())  # type: ignore[arg-type]
    # On Nov 20, old_promise derives as broken (deadline Nov 12) -> DB row gets updated
    # to broken + resolved_at, and new pending promise for Nov 28 succeeds!
    new_promise = service.create_promise(
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=Decimal("500.00"),
        promise_date=date(2026, 11, 28),
        actor_id=actor_id,
        reference_date=date(2026, 11, 20),
    )
    assert old_promise.status == "broken"
    assert old_promise.resolved_at == _at(date(2026, 11, 12))
    assert new_promise.status == "pending"

    # Attempting another promise while new_promise is still pending raises 409 conflict
    with pytest.raises(CustomerMemoryAmbiguityError):
        service.create_promise(
            customer_id=customer_id,
            invoice_id=invoice_id,
            promised_amount=Decimal("300.00"),
            promise_date=date(2026, 12, 5),
            actor_id=actor_id,
            reference_date=date(2026, 11, 21),
        )

    # Add a payment on Nov 29 that keeps new_promise as of Nov 30,
    # but list_promises(reference_date=Nov 25) MUST ignore Nov 29 payment!
    new_promise.created_at = _at(date(2026, 11, 20))
    access.records[Payment].append(
        SimpleNamespace(
            id=uuid4(),
            tenant_id=tenant_id,
            customer_id=customer_id,
            invoice_id=invoice_id,
            amount=Decimal("500.00"),
            payment_date=date(2026, 11, 29),
            method="bank_transfer",
        )
    )
    views_nov_25 = service.list_promises(customer_id, reference_date=date(2026, 11, 25))
    by_id_25 = {v.promise.id: v for v in views_nov_25}
    assert by_id_25[old_promise.id].status == "broken"
    assert by_id_25[new_promise.id].status == "pending"

    views_nov_30 = service.list_promises(customer_id, reference_date=date(2026, 11, 30))
    by_id_30 = {v.promise.id: v for v in views_nov_30}
    assert by_id_30[old_promise.id].status == "broken"
    assert by_id_30[new_promise.id].status == "kept"
    assert by_id_30[new_promise.id].resolved_at == _at(date(2026, 11, 29))


def test_customer_financials_report_date_filtering_and_dispute_fields(
    auth_env: tuple[TestClient, InMemorySession],
) -> None:
    client, fake_db = auth_env
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    customer = data["cust_a1"]

    disputed_inv = Invoice(
        id=uuid4(),
        tenant_id=data["tenant_a"].id,
        customer_id=customer.id,
        invoice_number="INV-DISP-1",
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 2, 1),
        amount=Decimal("400.00"),
        paid_amount=Decimal("0.00"),
        status="disputed",
        dispute_reason="Damaged pallet",
        disputed_by=data["owner_a"].id,
        disputed_at=_at(date(2026, 2, 5)),
    )
    future_inv = Invoice(
        id=uuid4(),
        tenant_id=data["tenant_a"].id,
        customer_id=customer.id,
        invoice_number="INV-FUTURE-1",
        invoice_date=date(2026, 4, 10),
        due_date=date(2026, 5, 10),
        amount=Decimal("900.00"),
        paid_amount=Decimal("0.00"),
        status="open",
        dispute_reason=None,
        disputed_by=None,
        disputed_at=None,
    )
    fake_db.add(disputed_inv)
    fake_db.add(future_inv)
    fake_db.add(
        Payment(
            id=uuid4(),
            tenant_id=data["tenant_a"].id,
            customer_id=customer.id,
            invoice_id=disputed_inv.id,
            amount=Decimal("100.00"),
            payment_date=date(2026, 2, 15),
            method="cash",
        )
    )
    fake_db.add(
        Payment(
            id=uuid4(),
            tenant_id=data["tenant_a"].id,
            customer_id=customer.id,
            invoice_id=disputed_inv.id,
            amount=Decimal("50.00"),
            payment_date=date(2026, 4, 5),
            method="cash",
        )
    )

    inv_resp = client.get(
        f"/api/v1/customers/{customer.id}/invoices",
        params={"report_date": "2026-03-31"},
        headers=owner_headers,
    )
    assert inv_resp.status_code == 200, inv_resp.text
    inv_body = inv_resp.json()
    assert inv_body["report_date"] == "2026-03-31"
    assert inv_body["total_outstanding"] == "300.00"
    assert inv_body["disputed_outstanding"] == "300.00"
    assert inv_body["disputed_invoice_count"] == 1
    assert [row["invoice_number"] for row in inv_body["invoices"]] == ["INV-DISP-1"]
    assert inv_body["invoices"][0]["dispute_reason"] == "Damaged pallet"

    pay_resp = client.get(
        f"/api/v1/customers/{customer.id}/payments",
        params={"report_date": "2026-03-31"},
        headers=owner_headers,
    )
    assert pay_resp.status_code == 200, pay_resp.text
    assert len(pay_resp.json()) == 1
    assert pay_resp.json()[0]["amount"] == "100.00"


def test_patch_customer_rbac_validation_audit_and_display_names(
    auth_env: tuple[TestClient, InMemorySession],
) -> None:
    client, fake_db = auth_env
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    manager_headers = _login_headers(
        client, "manager.a@example.synthetic", "ManagerPass123!"
    )
    collector_headers = _login_headers(
        client, "collector.a1@example.synthetic", "CollectorPass123!"
    )
    customer = data["cust_a1"]

    # Collector cannot PATCH
    assert (
        client.patch(
            f"/api/v1/customers/{customer.id}",
            headers=collector_headers,
            json={"tier": "strategic"},
        ).status_code
        == 403
    )

    # Cross-tenant customer returns 404
    assert (
        client.patch(
            f"/api/v1/customers/{data['cust_b1'].id}",
            headers=owner_headers,
            json={"tier": "strategic"},
        ).status_code
        == 404
    )

    # Empty payload -> 422
    assert (
        client.patch(
            f"/api/v1/customers/{customer.id}",
            headers=owner_headers,
            json={},
        ).status_code
        == 422
    )

    # Assigning a non-Collector user (Owner) -> 422
    assert (
        client.patch(
            f"/api/v1/customers/{customer.id}",
            headers=owner_headers,
            json={"assigned_collector": str(data["owner_a"].id)},
        ).status_code
        == 422
    )

    # Assigning a Collector from another tenant -> 422
    assert (
        client.patch(
            f"/api/v1/customers/{customer.id}",
            headers=owner_headers,
            json={"assigned_collector": str(data["owner_b"].id)},
        ).status_code
        == 422
    )

    # Finance Manager can edit fields and reassign to Collector A2
    patch_resp = client.patch(
        f"/api/v1/customers/{customer.id}",
        headers=manager_headers,
        json={
            "tier": "strategic",
            "assigned_collector": str(data["collector_a2"].id),
            "preferred_channel": "whatsapp",
            "phone": "+20 100 999 8888",
            "email": "NEW.CUST@EXAMPLE.SYNTHETIC",
            "contact_person": "Ahmed Hassan",
            "sales_rep": "Rep X",
            "payment_terms": "Net 45",
            "credit_limit": "250000.50",
            "status": "active",
        },
    )
    assert patch_resp.status_code == 200, patch_resp.text
    updated = patch_resp.json()
    assert updated["tier"] == "strategic"
    assert updated["assigned_collector"] == str(data["collector_a2"].id)
    assert updated["assigned_collector_name"] == "Collector A2"
    assert updated["preferred_channel"] == "whatsapp"
    assert updated["email"] == "new.cust@example.synthetic"
    assert updated["payment_terms"] == "Net 45"
    assert updated["credit_limit"] == "250000.50"

    # Audit log recorded with before and after
    audit = next(
        entry
        for entry in reversed(fake_db.tables[AuditLog])
        if entry.action == "customer.update" and entry.entity_id == str(customer.id)
    )
    assert audit.before["tier"] == "regular"
    assert audit.after["tier"] == "strategic"
    assert audit.before["assigned_collector"] == str(data["collector_a1"].id)
    assert audit.after["assigned_collector"] == str(data["collector_a2"].id)

    # Unassigning collector to null works cleanly
    unassign = client.patch(
        f"/api/v1/customers/{customer.id}",
        headers=owner_headers,
        json={"assigned_collector": None},
    )
    assert unassign.status_code == 200, unassign.text
    assert unassign.json()["assigned_collector"] is None
    assert unassign.json()["assigned_collector_name"] is None

    # List customers resolves assigned_collector_name cleanly
    listed = client.get("/api/v1/customers", headers=owner_headers)
    assert listed.status_code == 200
    by_id = {c["id"]: c for c in listed.json()}
    assert by_id[str(data["cust_a2"].id)]["assigned_collector_name"] == "Collector A2"
    assert by_id[str(customer.id)]["assigned_collector_name"] is None

    # Notes & Promises resolve author_name and recorded_by_name
    inv = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a2"].id,
        invoice_number="INV-NAME-1",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
        amount=Decimal("500.00"),
    )
    note_created = client.post(
        f"/api/v1/customers/{data['cust_a2'].id}/notes",
        headers=manager_headers,
        json={"text": "Spoke with finance director."},
    )
    assert note_created.status_code == 200, note_created.text
    assert note_created.json()["author_name"] == "Manager A"

    notes_listed = client.get(
        f"/api/v1/customers/{data['cust_a2'].id}/notes",
        headers=owner_headers,
    )
    assert notes_listed.status_code == 200
    assert notes_listed.json()[0]["author_name"] == "Manager A"

    promise_created = client.post(
        f"/api/v1/customers/{data['cust_a2'].id}/promises",
        headers=owner_headers,
        json={
            "invoice_id": str(inv.id),
            "promised_amount": "250.00",
            "promise_date": (date.today() + timedelta(days=5)).isoformat(),
        },
    )
    assert promise_created.status_code == 200, promise_created.text
    assert promise_created.json()["recorded_by_name"] == "Owner A"

    promises_listed = client.get(
        f"/api/v1/customers/{data['cust_a2'].id}/promises",
        headers=manager_headers,
    )
    assert promises_listed.status_code == 200
    assert promises_listed.json()[0]["recorded_by_name"] == "Owner A"


def test_collection_queue_schema_keys_unchanged() -> None:
    assert set(CollectionQueueResponse.model_fields) == {"report_date", "items"}
    assert set(CollectionQueueItemResponse.model_fields) == {
        "customer_id",
        "customer_name",
        "tier",
        "risk_score",
        "risk_level",
        "overdue_exposure",
        "max_days_overdue",
        "urgency_multiplier",
        "urgency_reasons",
        "priority",
        "suggested_action",
        "requires_manager_review",
        "credit_balance",
    }


def test_migration_0008_promise_pending_unique_sql() -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = (
        "postgresql+psycopg://postgres:postgres@localhost:5432/tahseel"
    )
    upgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0007_promise_source_provenance:0008_promise_pending_unique",
            "--sql",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert upgrade.returncode == 0, upgrade.stderr
    assert "DROP INDEX uq_promises_to_pay_tenant_invoice_active" in upgrade.stdout
    assert "deleted_at IS NULL AND status = 'pending'" in upgrade.stdout

    downgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "downgrade",
            "0008_promise_pending_unique:0007_promise_source_provenance",
            "--sql",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert downgrade.returncode == 0, downgrade.stderr
    assert "DROP INDEX uq_promises_to_pay_tenant_invoice_active" in downgrade.stdout
    assert "WHERE deleted_at IS NULL;" in downgrade.stdout


def test_calculate_opening_ar_exact_as_of_day_before_period_start() -> None:
    tenant_id = uuid4()
    cid = uuid4()
    inv1 = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=cid,
        invoice_number="INV-1",
        invoice_date=date(2026, 1, 15),
        due_date=date(2026, 2, 15),
        amount=Decimal("600.00"),
        status="open",
    )
    inv2 = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=cid,
        invoice_number="INV-2",
        invoice_date=date(2026, 3, 5),
        due_date=date(2026, 4, 5),
        amount=Decimal("400.00"),
        status="open",
    )
    pay_before = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=cid,
        invoice_id=inv1.id,
        amount=Decimal("150.00"),
        payment_date=date(2026, 2, 20),
    )
    pay_in_period = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=cid,
        invoice_id=inv1.id,
        amount=Decimal("200.00"),
        payment_date=date(2026, 3, 10),
    )
    access = CountingAccessStub(tenant_id)
    access.records[Invoice] = [inv1, inv2]
    access.records[Payment] = [pay_before, pay_in_period]
    access.records[PromiseToPay] = []

    loaded = load_financial_data(access, date(2026, 3, 31), include_promises=False)
    # As of 2026-02-28: inv1 has 600 - 150 = 450; inv2 not issued yet; pay_in_period not received yet
    assert calculate_opening_ar(loaded, date(2026, 3, 1)) == Decimal("450.00")
    assert calculate_opening_ar(loaded, date.min) == Decimal("0")
