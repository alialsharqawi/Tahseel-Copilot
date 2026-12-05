from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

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
    Tenant,
    TenantSettings,
    User,
)
from db.session import get_db
from db.tenant_access import TenantContext, TenantScopedDataAccess
from main import app
from services.health_report import calculate_health_report
from services.risk import calculate_customer_risk


BACKEND_DIR = Path(__file__).resolve().parents[1]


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


@pytest.fixture
def health_postgres_session(monkeypatch: pytest.MonkeyPatch):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run health-report PostgreSQL tests.")

    monkeypatch.setenv("DATABASE_URL", database_url)
    command.upgrade(Config(str(BACKEND_DIR / "alembic.ini")), "head")
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            database_name = connection.execute(
                text("SELECT current_database()")
            ).scalar_one()
            if database_name != "tahseel_test":
                pytest.skip(
                    "TEST_DATABASE_URL must point to 'tahseel_test'; "
                    f"refused database '{database_name}'."
                )
            connection.commit()
            transaction = connection.begin()
            session = Session(
                bind=connection,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                session.close()
                transaction.rollback()
    finally:
        engine.dispose()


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
    assert list(buckets) == ["Current", "1-30", "31-60", "61-90", "Over 90"]
    assert [
        (definition["key"], definition["lower_day"], definition["upper_day"])
        for definition in body["aging"]["bucket_definitions"]
    ] == [
        ("Current", None, None),
        ("1-30", 1, 30),
        ("31-60", 31, 60),
        ("61-90", 61, 90),
        ("Over 90", 91, None),
    ]
    assert {
        key: (
            bucket["total"],
            bucket["disputed_subtotal"],
            bucket["account_count"],
            bucket["invoice_count"],
        )
        for key, bucket in buckets.items()
    } == {
        "Current": ("200", "0", 1, 1),
        "1-30": ("50", "0", 1, 1),
        "31-60": ("500", "500", 1, 1),
        "61-90": ("0", "0", 0, 0),
        "Over 90": ("0", "0", 0, 0),
    }

    assert sum(body["risk_distribution"].values()) == 3
    assert body["risk_distribution"] == {
        "LOW": 2,
        "MEDIUM": 1,
        "HIGH": 0,
        "CRITICAL": 0,
    }
    assert body["expected_cash"]["next_7_days"]["availability"] == "unavailable"
    assert (
        body["expected_cash"]["next_7_days"]["unavailable_reason"]
        == "insufficient_history"
    )
    assert body["expected_cash"]["next_7_days"]["expected"] is None
    assert body["expected_cash"]["next_30_days"]["availability"] == "unavailable"
    assert (
        body["expected_cash"]["next_30_days"]["unavailable_reason"]
        == "insufficient_history"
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


def test_health_report_distribution_matches_t014_risk_service(health_client) -> None:
    client, access, _role, _accounts = health_client
    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )
    assert response.status_code == 200, response.text

    expected = {"LOW": 0, "MEDIUM": 0, "HIGH": 0, "CRITICAL": 0}
    for customer in access.records[Customer]:
        if customer.tenant_id != access.tenant_id:
            continue
        if any(
            invoice.customer_id == customer.id and invoice.invoice_date <= REPORT_DATE
            for invoice in access.records[Invoice]
        ):
            expected[
                calculate_customer_risk(access, customer.id, REPORT_DATE).level
            ] += 1

    assert response.json()["risk_distribution"] == expected
    assert sum(expected.values()) == 3
    assert expected["MEDIUM"] > 0


def test_health_report_customers_without_eligible_invoices_have_empty_distribution(
    health_client,
) -> None:
    client, access, _role, _accounts = health_client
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
    assert body["risk_distribution"] == {
        "LOW": 0,
        "MEDIUM": 0,
        "HIGH": 0,
        "CRITICAL": 0,
    }


def test_health_report_future_only_invoice_portfolio_is_empty(health_client) -> None:
    client, access, _role, _accounts = health_client
    for invoice in access.records[Invoice]:
        invoice.invoice_date = REPORT_DATE + timedelta(days=1)
        invoice.due_date = REPORT_DATE + timedelta(days=2)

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


def test_health_report_ignores_future_only_invoices_and_references(
    health_client,
) -> None:
    client, access, _role, accounts = health_client
    future_invoice = _invoice(
        access.tenant_id,
        accounts["current"].id,
        "INV-FUTURE",
        Decimal("75"),
        REPORT_DATE + timedelta(days=1),
        REPORT_DATE + timedelta(days=2),
    )
    access.records[Invoice].append(future_invoice)
    access.records[Payment].append(
        SimpleNamespace(
            id=uuid4(),
            tenant_id=access.tenant_id,
            customer_id=accounts["current"].id,
            invoice_id=future_invoice.id,
            amount=Decimal("25"),
            payment_date=REPORT_DATE,
        )
    )
    access.records[PromiseToPay].append(
        SimpleNamespace(
            id=uuid4(),
            tenant_id=access.tenant_id,
            customer_id=accounts["current"].id,
            invoice_id=future_invoice.id,
            promised_amount=Decimal("25"),
            promise_date=REPORT_DATE + timedelta(days=2),
            status="pending",
            created_at=_at(REPORT_DATE),
            resolved_at=None,
        )
    )

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_state"] == "available"
    assert body["total_outstanding"] == "750"
    assert body["risk_distribution"] == {
        "LOW": 2,
        "MEDIUM": 1,
        "HIGH": 0,
        "CRITICAL": 0,
    }


def test_health_report_all_paid_portfolio_has_available_zero_forecast(
    health_client,
) -> None:
    client, access, _role, accounts = health_client
    existing_payment = access.records[Payment][0]
    existing_payment.amount = Decimal("100")
    access.records[Payment].extend(
        [
            SimpleNamespace(
                id=uuid4(),
                tenant_id=access.tenant_id,
                customer_id=accounts[name].id,
                invoice_id=invoice.id,
                amount=invoice.amount,
                payment_date=REPORT_DATE,
            )
            for name, invoice in zip(
                ("current", "disputed"),
                (access.records[Invoice][0], access.records[Invoice][2]),
                strict=True,
            )
        ]
    )

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_state"] == "available"
    assert body["total_outstanding"] == "0"
    assert body["expected_cash"]["next_7_days"]["availability"] == "available"
    assert body["expected_cash"]["next_7_days"]["expected"] == "0"
    assert body["expected_cash"]["next_7_days"]["unavailable_reason"] is None
    assert body["expected_cash"]["next_30_days"]["availability"] == "available"
    assert body["expected_cash"]["next_30_days"]["expected"] == "0"


def test_health_report_requires_manager_permission(health_client) -> None:
    client, _access, role, _accounts = health_client
    role["value"] = Role.COLLECTOR

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 403


def test_health_report_allows_finance_manager(health_client) -> None:
    client, _access, role, _accounts = health_client
    role["value"] = Role.FINANCE_MANAGER

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text


def test_health_report_tenant_isolation(health_client) -> None:
    client, _access, _role, accounts = health_client

    response = client.get(
        "/api/v1/receivables/health-report",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    serialized = response.text
    assert str(accounts["foreign"].id) not in serialized
    assert "FOREIGN-INV" not in serialized
    assert "999" not in serialized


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
    priorities = [item["priority"] for item in items]
    assert priorities == sorted(priorities, reverse=True)
    assert items[0]["priority"] == max(priorities)


def test_health_report_isolation_with_real_tenant_scoped_access(
    health_postgres_session: Session,
    capsys: pytest.CaptureFixture[str],
) -> None:
    session = health_postgres_session
    suffix = uuid4().hex
    tenant_a = Tenant(name=f"T032 A {suffix}", industry="distribution")
    tenant_b = Tenant(name=f"T032 B {suffix}", industry="distribution")
    session.add_all((tenant_a, tenant_b))
    session.flush()

    owner_a = User(
        tenant_id=tenant_a.id,
        name="T032 Owner A",
        email=f"t032-a-{suffix}@example.test",
        password_hash="synthetic-test-hash",
        role=Role.OWNER.value,
    )
    owner_b = User(
        tenant_id=tenant_b.id,
        name="T032 Owner B",
        email=f"t032-b-{suffix}@example.test",
        password_hash="synthetic-test-hash",
        role=Role.OWNER.value,
    )
    customer_a = Customer(
        tenant_id=tenant_a.id,
        name="Tenant A customer",
        payment_terms="Net 30",
        tier="regular",
        status="active",
    )
    customer_b = Customer(
        tenant_id=tenant_b.id,
        name="Tenant B customer",
        payment_terms="Net 30",
        tier="regular",
        status="active",
    )
    session.add_all((owner_a, owner_b, customer_a, customer_b))
    session.flush()
    session.add_all(
        (
            TenantSettings(
                tenant_id=tenant_a.id,
                settings=TenantSettingsSchema().model_dump(mode="json"),
            ),
            TenantSettings(
                tenant_id=tenant_b.id,
                settings=TenantSettingsSchema().model_dump(mode="json"),
            ),
        )
    )
    invoice_a = Invoice(
        tenant_id=tenant_a.id,
        customer_id=customer_a.id,
        invoice_number=f"A-{suffix}",
        invoice_date=REPORT_DATE - timedelta(days=30),
        due_date=REPORT_DATE - timedelta(days=10),
        amount=Decimal("100.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    invoice_b = Invoice(
        tenant_id=tenant_b.id,
        customer_id=customer_b.id,
        invoice_number=f"FOREIGN-{suffix}",
        invoice_date=REPORT_DATE - timedelta(days=30),
        due_date=REPORT_DATE - timedelta(days=10),
        amount=Decimal("999.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    session.add_all((invoice_a, invoice_b))
    session.flush()
    session.add_all(
        (
            Payment(
                tenant_id=tenant_a.id,
                customer_id=customer_a.id,
                invoice_id=invoice_a.id,
                amount=Decimal("20.00"),
                payment_date=REPORT_DATE - timedelta(days=1),
                method="bank_transfer",
            ),
            Payment(
                tenant_id=tenant_b.id,
                customer_id=customer_b.id,
                invoice_id=invoice_b.id,
                amount=Decimal("1.00"),
                payment_date=REPORT_DATE - timedelta(days=1),
                method="bank_transfer",
            ),
            PromiseToPay(
                tenant_id=tenant_b.id,
                customer_id=customer_b.id,
                invoice_id=invoice_b.id,
                promised_amount=Decimal("500.00"),
                promise_date=REPORT_DATE + timedelta(days=2),
                status="pending",
                source="ui",
                recorded_by=owner_b.id,
            ),
        )
    )
    session.flush()

    class CountingAccess:
        def __init__(self, access: TenantScopedDataAccess) -> None:
            self.access = access
            self.query_count = 0
            self.row_count = 0

        def __getattr__(self, name: str):
            return getattr(self.access, name)

        def get(self, *args, **kwargs):
            self.query_count += 1
            record = self.access.get(*args, **kwargs)
            self.row_count += int(record is not None)
            return record

        def list(self, *args, **kwargs):
            self.query_count += 1
            records = self.access.list(*args, **kwargs)
            self.row_count += len(records)
            return records

    access_a = CountingAccess(
        TenantScopedDataAccess(session, TenantContext(tenant_a.id))
    )
    report = calculate_health_report(access_a, REPORT_DATE)
    with capsys.disabled():
        print(
            "T-032 one-customer PostgreSQL report: "
            f"{access_a.query_count} tenant-access queries, "
            f"{access_a.row_count} rows materialized"
        )

    assert access_a.query_count <= 20
    assert access_a.row_count <= 15
    assert report.total_outstanding == Decimal("80.00")
    assert sum(report.risk_distribution.values()) == 1
    assert [item.customer_id for item in report.top_accounts] == [customer_a.id]
    serialized = repr(report)
    assert str(customer_b.id) not in serialized
    assert f"FOREIGN-{suffix}" not in serialized
    assert "998" not in serialized
