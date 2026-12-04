from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from auth.dependencies import AuthenticatedUser, get_current_user, get_tenant_access
from auth.permissions import Role
from configuration.schemas import TenantSettingsSchema
from db.models import (
    Customer,
    CustomerNote,
    DraftVersion,
    Invoice,
    Payment,
    PromiseToPay,
    Recommendation,
    TenantSettings,
)
from db.session import get_db
from main import app


REPORT_DATE = date(2026, 12, 4)


class HealthAccessStub:
    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id
        self.records: dict[type[object], list[object]] = {}

    def get(self, model: type[object], record_id: UUID) -> object | None:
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
        records = [
            record
            for record in self.records.get(model, [])
            if getattr(record, "tenant_id", None) == self.tenant_id
        ]
        for condition in conditions:
            field_name = condition.left.key
            if condition.operator.__name__ == "in_op":
                values = condition.right.value
                records = [
                    record
                    for record in records
                    if getattr(record, field_name) in values
                ]
            else:
                expected = condition.right.value
                records = [
                    record
                    for record in records
                    if getattr(record, field_name) == expected
                ]
        return records[:limit] if limit is not None else records


def _at(value: date) -> datetime:
    return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)


def _customer(tenant_id: UUID, name: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        name=name,
        tier="regular",
        preferred_channel="call",
        assigned_collector=None,
    )


def _invoice(
    tenant_id: UUID,
    customer_id: UUID,
    number: str,
    amount: Decimal,
    invoice_date: date,
    due_date: date,
    status: str = "open",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number=number,
        invoice_date=invoice_date,
        due_date=due_date,
        amount=amount,
        paid_amount=Decimal("0"),
        status=status,
    )


@pytest.fixture
def health_client(monkeypatch: pytest.MonkeyPatch):
    tenant_id = uuid4()
    user_id = uuid4()
    access = HealthAccessStub(tenant_id)
    role = {"value": Role.OWNER}

    current = _customer(tenant_id, "Current account")
    overdue = _customer(tenant_id, "Overdue account")
    disputed = _customer(tenant_id, "Disputed account")
    foreign = _customer(uuid4(), "Foreign account")
    access.records[Customer] = [current, overdue, disputed, foreign]
    access.records[TenantSettings] = [
        SimpleNamespace(
            id=tenant_id,
            tenant_id=tenant_id,
            settings=TenantSettingsSchema().model_dump(mode="json"),
        )
    ]

    current_invoice = _invoice(
        tenant_id,
        current.id,
        "INV-CURRENT",
        Decimal("200"),
        REPORT_DATE - timedelta(days=10),
        REPORT_DATE + timedelta(days=5),
    )
    overdue_invoice = _invoice(
        tenant_id,
        overdue.id,
        "INV-OVERDUE",
        Decimal("100"),
        REPORT_DATE - timedelta(days=30),
        REPORT_DATE - timedelta(days=14),
    )
    disputed_invoice = _invoice(
        tenant_id,
        disputed.id,
        "INV-DISPUTED",
        Decimal("500"),
        REPORT_DATE - timedelta(days=100),
        REPORT_DATE - timedelta(days=33),
        status="disputed",
    )
    foreign_invoice = _invoice(
        foreign.tenant_id,
        foreign.id,
        "FOREIGN-INV",
        Decimal("999"),
        REPORT_DATE - timedelta(days=30),
        REPORT_DATE - timedelta(days=10),
    )
    access.records[Invoice] = [
        current_invoice,
        overdue_invoice,
        disputed_invoice,
        foreign_invoice,
    ]
    access.records[Payment] = [
        SimpleNamespace(
            id=uuid4(),
            tenant_id=tenant_id,
            customer_id=overdue.id,
            invoice_id=overdue_invoice.id,
            amount=Decimal("50"),
            payment_date=REPORT_DATE - timedelta(days=1),
        )
    ]
    access.records[PromiseToPay] = []
    access.records[CustomerNote] = []
    access.records[Recommendation] = []
    access.records[DraftVersion] = []

    def current_user() -> AuthenticatedUser:
        return AuthenticatedUser(
            id=user_id,
            tenant_id=tenant_id,
            name="Synthetic Owner",
            email="owner@example.test",
            role=role["value"],
        )

    monkeypatch.setitem(app.dependency_overrides, get_current_user, current_user)
    monkeypatch.setitem(app.dependency_overrides, get_tenant_access, lambda: access)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: object())
    with TestClient(app) as client:
        yield (
            client,
            access,
            role,
            {
                "current": current,
                "overdue": overdue,
                "disputed": disputed,
                "foreign": foreign,
            },
        )
    app.dependency_overrides.clear()


def test_health_report_uses_existing_engines_and_disputed_semantics(
    health_client,
) -> None:
    client, _access, _role, accounts = health_client

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["report_date"] == REPORT_DATE.isoformat()
    assert body["data_state"] == "available"
    assert body["total_outstanding"] == "750"
    assert body["overdue_outstanding"] == "550"
    assert body["disputed_subtotal"] == "500"
    assert body["aging"]["disputed_subtotal"] == "500"

    buckets = {bucket["key"]: bucket for bucket in body["aging"]["buckets"]}
    assert buckets["Current"]["total"] == "200"
    assert buckets["1-30"]["total"] == "50"
    assert buckets["31-60"]["total"] == "500"
    assert buckets["31-60"]["disputed_subtotal"] == "500"
    assert buckets["31-60"]["invoice_count"] == 1
    assert buckets["31-60"]["account_count"] == 1

    assert sum(body["risk_distribution"].values()) == 3
    assert (
        body["risk_distribution"]["CRITICAL"] + body["risk_distribution"]["HIGH"] >= 0
    )
    assert body["top_accounts"]["availability"] == "available"
    assert len(body["top_accounts"]["items"]) == 1
    top = body["top_accounts"]["items"][0]
    assert top["customer_id"] == str(accounts["overdue"].id)
    assert top["overdue_exposure"] == "50"
    assert top["priority"] == 100


def test_health_report_empty_data_state(health_client) -> None:
    client, access, _role, _accounts = health_client
    access.records[Customer] = []
    access.records[Invoice] = []
    access.records[Payment] = []
    access.records[PromiseToPay] = []

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_state"] == "empty"
    assert body["total_outstanding"] == "0"
    assert body["risk_distribution"] == {
        "LOW": 0,
        "MEDIUM": 0,
        "HIGH": 0,
        "CRITICAL": 0,
    }
    assert body["top_accounts"]["items"] == []
    assert all(
        bucket["total"] == "0" and bucket["disputed_subtotal"] == "0"
        for bucket in body["aging"]["buckets"]
    )


def test_health_report_requires_manager_permission(health_client) -> None:
    client, _access, role, _accounts = health_client
    role["value"] = Role.COLLECTOR

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 403


def test_health_report_tenant_isolation(health_client) -> None:
    client, _access, _role, accounts = health_client

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    serialized = response.text
    assert str(accounts["foreign"].id) not in serialized


def test_health_report_top_accounts_is_limited_to_twenty(health_client) -> None:
    client, access, _role, _accounts = health_client
    extra_customers = [
        _customer(access.tenant_id, f"Extra {index}") for index in range(25)
    ]
    access.records[Customer].extend(extra_customers)
    extra_invoices = []
    extra_payments = []
    for index, extra in enumerate(extra_customers):
        extra_invoice = _invoice(
            access.tenant_id,
            extra.id,
            f"EXTRA-{index}",
            Decimal(str(25 + index)),
            REPORT_DATE - timedelta(days=40),
            REPORT_DATE - timedelta(days=15),
        )
        extra_invoices.append(extra_invoice)
        extra_payments.append(
            SimpleNamespace(
                id=uuid4(),
                tenant_id=access.tenant_id,
                customer_id=extra.id,
                invoice_id=extra_invoice.id,
                amount=Decimal("1"),
                payment_date=REPORT_DATE - timedelta(days=1),
            )
        )
    access.records[Invoice].extend(extra_invoices)
    access.records[Payment].extend(extra_payments)

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    items = response.json()["top_accounts"]["items"]
    assert len(items) == 20
