from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from api.v1.dashboard import get_executive_dashboard
from auth.permissions import Role
from auth.security import verify_password
from db.models import (
    AuditLog,
    Customer,
    Invoice,
    Payment,
    PromiseToPay,
    Tenant,
    TenantSettings,
    User,
)
from db.tenant_access import TenantContext, TenantScopedDataAccess
from scripts.generate_synthetic_data import (
    DEFAULT_REFERENCE_DATE,
    DEFAULT_SEED,
    DEFAULT_TENANT_ID,
    generate_synthetic_data,
)
from scripts.seed_demo import (
    load_or_generate_fixture,
    resolve_demo_config,
    seed_demo_data,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = BACKEND_DIR / "alembic.ini"


def _demo_env(
    *,
    owner_pw: str = "OwnerDemoPass!2026",
    manager_pw: str = "ManagerDemoPass!2026",
    collector_pw: str = "CollectorDemoPass!2026",
) -> dict[str, str]:
    return {
        "DEMO_TENANT_NAME": "Test Synthetic Distributor",
        "DEMO_TENANT_INDUSTRY": "B2B Distribution",
        "DEMO_OWNER_EMAIL": "owner@example.synthetic",
        "DEMO_OWNER_PASSWORD": owner_pw,
        "DEMO_FINANCE_MANAGER_EMAIL": "finance.manager@example.synthetic",
        "DEMO_FINANCE_MANAGER_PASSWORD": manager_pw,
        "DEMO_COLLECTOR_1_EMAIL": "collector.1@example.synthetic",
        "DEMO_COLLECTOR_2_EMAIL": "collector.2@example.synthetic",
        "DEMO_COLLECTOR_3_EMAIL": "collector.3@example.synthetic",
        "DEMO_COLLECTOR_PASSWORD": collector_pw,
    }


@pytest.fixture
def postgres_session(monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip(
            "Set TEST_DATABASE_URL to run demo-seed PostgreSQL integration tests."
        )

    monkeypatch.setenv("DATABASE_URL", database_url)
    command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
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


def test_resolve_demo_config_requires_non_empty_passwords() -> None:
    env = _demo_env()
    del env["DEMO_OWNER_PASSWORD"]

    with pytest.raises(ValueError, match="DEMO_OWNER_PASSWORD"):
        resolve_demo_config(env=env)


def test_resolve_demo_config_validates_password_strength() -> None:
    env = _demo_env(manager_pw="short")

    with pytest.raises(ValueError, match="DEMO_FINANCE_MANAGER_PASSWORD"):
        resolve_demo_config(env=env)


def test_resolve_demo_config_supports_shared_and_per_collector_passwords() -> None:
    config = resolve_demo_config(
        env={
            "DEMO_USER_PASSWORD": "SharedDemoPassword1!",
            "DEMO_COLLECTOR_2_PASSWORD": "CollectorTwoPass1!",
        }
    )

    by_email = {user.email: user for user in config.users}
    assert by_email["owner@example.synthetic"].password == "SharedDemoPassword1!"
    assert (
        by_email["finance.manager@example.synthetic"].password == "SharedDemoPassword1!"
    )
    assert by_email["collector.1@example.synthetic"].password == "SharedDemoPassword1!"
    assert by_email["collector.2@example.synthetic"].password == "CollectorTwoPass1!"
    assert by_email["collector.3@example.synthetic"].password == "SharedDemoPassword1!"


def test_resolve_demo_config_rejects_duplicate_emails() -> None:
    env = _demo_env()
    env["DEMO_FINANCE_MANAGER_EMAIL"] = "OWNER@example.synthetic"

    with pytest.raises(ValueError, match="must be unique"):
        resolve_demo_config(env=env)


def test_load_or_generate_fixture_rejects_tenant_mismatch(tmp_path: Path) -> None:
    fixture = generate_synthetic_data(tenant_id=DEFAULT_TENANT_ID)
    fixture_path = tmp_path / "fixture.json"
    import json

    fixture_path.write_text(json.dumps(fixture), encoding="utf-8")

    with pytest.raises(ValueError, match="does not match"):
        load_or_generate_fixture(
            tenant_id=uuid4(),
            fixture_path=fixture_path,
            explicit_tenant_id=True,
        )


def test_seed_demo_data_creates_tenant_linked_records_and_repeats_safely(
    postgres_session: Session,
) -> None:
    tenant_id = uuid4()
    env = _demo_env()
    config = resolve_demo_config(tenant_id=tenant_id, env=env)
    fixture = generate_synthetic_data(
        seed=DEFAULT_SEED,
        reference_date=DEFAULT_REFERENCE_DATE,
        tenant_id=tenant_id,
    )

    first = seed_demo_data(postgres_session, config=config, fixture=fixture)

    assert first.tenant_id == tenant_id
    assert first.tenant_created is True
    assert first.users_created == 5
    assert first.users_existing == 0
    assert first.settings_seeded is True
    assert first.customers_created == 120
    assert first.invoices_created == 1500
    assert first.payments_created == 2500
    assert first.promises_created == 30

    users = list(
        postgres_session.scalars(select(User).where(User.tenant_id == tenant_id)).all()
    )
    assert len(users) == 5
    role_counts = {
        role: sum(user.role == role.value for user in users)
        for role in (Role.OWNER, Role.FINANCE_MANAGER, Role.COLLECTOR)
    }
    assert role_counts == {
        Role.OWNER: 1,
        Role.FINANCE_MANAGER: 1,
        Role.COLLECTOR: 3,
    }
    user_by_email = {user.email: user for user in users}
    assert verify_password(
        env["DEMO_OWNER_PASSWORD"],
        user_by_email["owner@example.synthetic"].password_hash,
    )
    assert verify_password(
        env["DEMO_FINANCE_MANAGER_PASSWORD"],
        user_by_email["finance.manager@example.synthetic"].password_hash,
    )
    assert verify_password(
        env["DEMO_COLLECTOR_PASSWORD"],
        user_by_email["collector.1@example.synthetic"].password_hash,
    )

    collector_ids = {user.id for user in users if user.role == Role.COLLECTOR.value}
    customers = list(
        postgres_session.scalars(
            select(Customer).where(Customer.tenant_id == tenant_id)
        ).all()
    )
    invoices = list(
        postgres_session.scalars(
            select(Invoice).where(Invoice.tenant_id == tenant_id)
        ).all()
    )
    payments = list(
        postgres_session.scalars(
            select(Payment).where(Payment.tenant_id == tenant_id)
        ).all()
    )
    promises = list(
        postgres_session.scalars(
            select(PromiseToPay).where(PromiseToPay.tenant_id == tenant_id)
        ).all()
    )

    assert len(customers) == 120
    assert len(invoices) == 1500
    assert len(payments) == 2500
    assert len(promises) == 30

    customer_ids = {customer.id for customer in customers}
    invoice_by_id = {invoice.id: invoice for invoice in invoices}
    assert all(customer.assigned_collector in collector_ids for customer in customers)
    assert all(invoice.customer_id in customer_ids for invoice in invoices)
    assert all(
        invoice.disputed_by in collector_ids
        for invoice in invoices
        if invoice.status == "disputed"
    )
    assert all(
        payment.customer_id == invoice_by_id[payment.invoice_id].customer_id
        for payment in payments
    )
    assert all(
        promise.customer_id == invoice_by_id[promise.invoice_id].customer_id
        and promise.recorded_by in collector_ids
        for promise in promises
    )

    settings = postgres_session.get(TenantSettings, tenant_id)
    assert settings is not None
    audit_actions = {
        entry.action
        for entry in postgres_session.scalars(
            select(AuditLog).where(AuditLog.tenant_id == tenant_id)
        ).all()
    }
    assert {"tenant_settings.seed", "demo.seed"}.issubset(audit_actions)

    # Confirm repeat execution is non-destructive and preserves manual edits.
    sample_customer = customers[0]
    sample_customer.contact_person = "Preserved Local Edit"
    postgres_session.flush()

    second = seed_demo_data(postgres_session, config=config, fixture=fixture)

    assert second.tenant_created is False
    assert second.users_created == 0
    assert second.users_existing == 5
    assert second.settings_seeded is False
    assert second.customers_created == 0
    assert second.customers_existing == 120
    assert second.invoices_created == 0
    assert second.invoices_existing == 1500
    assert second.payments_created == 0
    assert second.payments_existing == 2500
    assert second.promises_created == 0
    assert second.promises_existing == 30

    refreshed_customer = postgres_session.get(Customer, sample_customer.id)
    assert refreshed_customer is not None
    assert refreshed_customer.contact_person == "Preserved Local Edit"

    # Confirm seeded data works directly with the executive dashboard calculation path.
    dashboard = get_executive_dashboard(
        report_date=date(2026, 11, 30),
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        access=TenantScopedDataAccess(postgres_session, TenantContext(tenant_id)),
    )
    assert dashboard.data_state == "available"
    assert dashboard.kpis.total_receivables > Decimal("0")
    assert dashboard.kpis.overdue_receivables > Decimal("0")
    assert len(dashboard.top_accounts.items) == 5


def test_seed_demo_data_keeps_unrelated_tenants_isolated(
    postgres_session: Session,
) -> None:
    other_tenant = Tenant(name="Other Unrelated Tenant", industry="Wholesale")
    postgres_session.add(other_tenant)
    postgres_session.flush()

    demo_tenant_id = uuid4()
    config = resolve_demo_config(tenant_id=demo_tenant_id, env=_demo_env())
    fixture = generate_synthetic_data(tenant_id=demo_tenant_id)
    seed_demo_data(postgres_session, config=config, fixture=fixture)

    assert (
        postgres_session.scalars(
            select(Customer).where(Customer.tenant_id == other_tenant.id)
        ).all()
        == []
    )
    assert (
        postgres_session.scalars(
            select(User).where(User.tenant_id == other_tenant.id)
        ).all()
        == []
    )
    # The demo tenant itself received seeded records; isolation applies only
    # to unrelated tenants.
    assert (
        postgres_session.scalars(
            select(Customer).where(Customer.tenant_id == demo_tenant_id)
        ).all()
        != []
    )
