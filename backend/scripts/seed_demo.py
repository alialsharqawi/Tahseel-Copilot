from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from auth.permissions import Role
from auth.security import hash_password, validate_password_strength
from configuration.service import TenantConfigurationService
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
from db.session import get_session_factory
from db.tenant_access import TenantContext, TenantScopedDataAccess
from scripts.generate_synthetic_data import (
    DEFAULT_OUTPUT_PATH,
    DEFAULT_REFERENCE_DATE,
    DEFAULT_SEED,
    DEFAULT_TENANT_ID,
    _uuid,
    generate_synthetic_data,
    validate_synthetic_data,
)

DEFAULT_DEMO_TENANT_NAME = "Synthetic Demo Distributor"
DEFAULT_DEMO_TENANT_INDUSTRY = "B2B Distribution"
DEFAULT_OWNER_EMAIL = "owner@example.synthetic"
DEFAULT_FINANCE_MANAGER_EMAIL = "finance.manager@example.synthetic"
DEFAULT_COLLECTOR_EMAILS = (
    "collector.1@example.synthetic",
    "collector.2@example.synthetic",
    "collector.3@example.synthetic",
)

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@dataclass(frozen=True)
class DemoUserSpec:
    """Resolved non-secret and credential inputs for a single demo user."""

    user_id: UUID
    name: str
    email: str
    role: Role
    password: str
    required_for_fixture: bool = False


@dataclass(frozen=True)
class DemoConfig:
    """Validated demo tenant and user configuration resolved from env/CLI."""

    tenant_id: UUID
    tenant_name: str
    tenant_industry: str
    users: tuple[DemoUserSpec, ...]


@dataclass(frozen=True)
class DemoSeedResult:
    """Summary of records created or preserved by a demo seed run."""

    tenant_id: UUID
    tenant_created: bool
    users_created: int
    users_existing: int
    settings_seeded: bool
    customers_created: int
    customers_existing: int
    invoices_created: int
    invoices_existing: int
    payments_created: int
    payments_existing: int
    promises_created: int
    promises_existing: int


def _normalize_email(value: str, env_name: str) -> str:
    normalized = value.strip().lower()
    if not _EMAIL_PATTERN.match(normalized):
        raise ValueError(f"{env_name} must be a valid email address.")
    return normalized


def _resolve_password(
    env: Mapping[str, str],
    primary_key: str,
    *fallback_keys: str,
) -> str:
    checked_keys = (primary_key, *fallback_keys)
    for key in checked_keys:
        raw = env.get(key, "")
        if raw and raw.strip():
            try:
                validate_password_strength(raw)
            except ValueError as exc:
                raise ValueError(f"{key}: {exc}") from exc
            return raw
    joined = " or ".join(checked_keys)
    raise ValueError(
        f"Missing required demo password environment variable: set {joined}."
    )


def resolve_demo_config(
    *,
    tenant_id: UUID = DEFAULT_TENANT_ID,
    tenant_name: str | None = None,
    tenant_industry: str | None = None,
    env: Mapping[str, str] | None = None,
) -> DemoConfig:
    """Build and validate demo tenant and user configuration from environment."""
    source_env = os.environ if env is None else env
    resolved_tenant_name = (
        tenant_name or source_env.get("DEMO_TENANT_NAME") or DEFAULT_DEMO_TENANT_NAME
    ).strip()
    if not resolved_tenant_name:
        raise ValueError("DEMO_TENANT_NAME must not be empty.")

    resolved_industry = (
        tenant_industry
        or source_env.get("DEMO_TENANT_INDUSTRY")
        or DEFAULT_DEMO_TENANT_INDUSTRY
    ).strip()
    if not resolved_industry:
        raise ValueError("DEMO_TENANT_INDUSTRY must not be empty.")

    owner_email = _normalize_email(
        source_env.get("DEMO_OWNER_EMAIL") or DEFAULT_OWNER_EMAIL,
        "DEMO_OWNER_EMAIL",
    )
    manager_email = _normalize_email(
        source_env.get("DEMO_FINANCE_MANAGER_EMAIL") or DEFAULT_FINANCE_MANAGER_EMAIL,
        "DEMO_FINANCE_MANAGER_EMAIL",
    )

    owner_password = _resolve_password(
        source_env, "DEMO_OWNER_PASSWORD", "DEMO_USER_PASSWORD"
    )
    manager_password = _resolve_password(
        source_env, "DEMO_FINANCE_MANAGER_PASSWORD", "DEMO_USER_PASSWORD"
    )

    users: list[DemoUserSpec] = [
        DemoUserSpec(
            user_id=_uuid(tenant_id, "owner", 1),
            name="Synthetic Demo Owner",
            email=owner_email,
            role=Role.OWNER,
            password=owner_password,
        ),
        DemoUserSpec(
            user_id=_uuid(tenant_id, "finance_manager", 1),
            name="Synthetic Demo Finance Manager",
            email=manager_email,
            role=Role.FINANCE_MANAGER,
            password=manager_password,
        ),
    ]

    for index, default_email in enumerate(DEFAULT_COLLECTOR_EMAILS, start=1):
        email_var = f"DEMO_COLLECTOR_{index}_EMAIL"
        collector_email = _normalize_email(
            source_env.get(email_var) or default_email,
            email_var,
        )
        collector_password = _resolve_password(
            source_env,
            f"DEMO_COLLECTOR_{index}_PASSWORD",
            "DEMO_COLLECTOR_PASSWORD",
            "DEMO_USER_PASSWORD",
        )
        users.append(
            DemoUserSpec(
                user_id=_uuid(tenant_id, "collector", index),
                name=f"Synthetic Demo Collector {index}",
                email=collector_email,
                role=Role.COLLECTOR,
                password=collector_password,
                required_for_fixture=True,
            )
        )

    seen_emails: set[str] = set()
    for user in users:
        if user.email in seen_emails:
            raise ValueError(
                f"Demo user emails must be unique within a tenant; duplicate: {user.email}"
            )
        seen_emails.add(user.email)

    return DemoConfig(
        tenant_id=tenant_id,
        tenant_name=resolved_tenant_name,
        tenant_industry=resolved_industry,
        users=tuple(users),
    )


def load_or_generate_fixture(
    *,
    tenant_id: UUID = DEFAULT_TENANT_ID,
    seed: int = DEFAULT_SEED,
    reference_date: date = DEFAULT_REFERENCE_DATE,
    fixture_path: Path | None = None,
    explicit_tenant_id: bool = False,
) -> dict[str, Any]:
    """Load the validated canonical fixture when applicable, or generate one."""
    if fixture_path is not None:
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        validate_synthetic_data(fixture)
        fixture_tenant_id = UUID(fixture["metadata"]["tenant_id"])
        if explicit_tenant_id and fixture_tenant_id != tenant_id:
            raise ValueError(
                "--tenant-id does not match the fixture metadata tenant_id."
            )
        return fixture

    if (
        tenant_id == DEFAULT_TENANT_ID
        and seed == DEFAULT_SEED
        and reference_date == DEFAULT_REFERENCE_DATE
        and DEFAULT_OUTPUT_PATH.exists()
    ):
        fixture = json.loads(DEFAULT_OUTPUT_PATH.read_text(encoding="utf-8"))
        validate_synthetic_data(fixture)
        return fixture

    return generate_synthetic_data(
        seed=seed,
        reference_date=reference_date,
        tenant_id=tenant_id,
    )


def _upsert_demo_users(
    session: Session,
    config: DemoConfig,
) -> tuple[User, int, int]:
    """Insert missing demo users without overwriting existing user records."""
    created = 0
    existing = 0
    owner_user: User | None = None

    for spec in config.users:
        by_id = session.scalar(select(User).where(User.id == spec.user_id))
        if by_id is not None:
            if by_id.tenant_id != config.tenant_id:
                raise ValueError(
                    f"User {spec.user_id} already exists under a different tenant."
                )
            if by_id.role != spec.role.value:
                raise ValueError(
                    f"Existing demo user {spec.user_id} has role {by_id.role}, "
                    f"expected {spec.role.value}."
                )
            existing += 1
            if spec.role is Role.OWNER:
                owner_user = by_id
            continue

        by_email = session.scalar(
            select(User).where(
                User.tenant_id == config.tenant_id,
                func.lower(User.email) == spec.email,
            )
        )
        if by_email is not None:
            if spec.required_for_fixture:
                raise ValueError(
                    f"Email {spec.email} is already assigned to another user ID in "
                    f"tenant {config.tenant_id}; set a distinct email for {spec.name}."
                )
            if by_email.role != spec.role.value:
                raise ValueError(
                    f"Existing user {spec.email} has role {by_email.role}, "
                    f"expected {spec.role.value}."
                )
            existing += 1
            if spec.role is Role.OWNER:
                owner_user = by_email
            continue

        user = User(
            id=spec.user_id,
            tenant_id=config.tenant_id,
            name=spec.name,
            email=spec.email,
            password_hash=hash_password(spec.password),
            role=spec.role.value,
        )
        session.add(user)
        created += 1
        if spec.role is Role.OWNER:
            owner_user = user

    if owner_user is None:
        raise RuntimeError("Owner user could not be resolved during demo seeding.")

    session.flush()
    return owner_user, created, existing


def seed_demo_data(
    session: Session,
    *,
    config: DemoConfig,
    fixture: dict[str, Any],
) -> DemoSeedResult:
    """Seed one demo tenant, role accounts, default settings, and receivables data."""
    validate_synthetic_data(fixture)
    fixture_tenant_id = UUID(fixture["metadata"]["tenant_id"])
    if fixture_tenant_id != config.tenant_id:
        raise ValueError(
            "Fixture tenant_id does not match the configured demo tenant_id."
        )

    configured_collector_ids = {
        str(user.user_id) for user in config.users if user.role is Role.COLLECTOR
    }
    required_user_ids = set(fixture["metadata"]["required_user_ids"])
    if not required_user_ids.issubset(configured_collector_ids):
        raise ValueError(
            "Fixture required_user_ids do not match the configured demo collectors."
        )

    tenant = session.get(Tenant, config.tenant_id)
    tenant_created = False
    if tenant is None:
        tenant = Tenant(
            id=config.tenant_id,
            name=config.tenant_name,
            industry=config.tenant_industry,
        )
        session.add(tenant)
        session.flush()
        tenant_created = True

    owner_user, users_created, users_existing = _upsert_demo_users(session, config)

    access = TenantScopedDataAccess(session, TenantContext(config.tenant_id))
    settings_existed = access.get(TenantSettings, config.tenant_id) is not None
    TenantConfigurationService(access).seed_default_settings(
        config.tenant_id,
        owner_user.id,
    )
    settings_seeded = not settings_existed

    existing_customer_ids = set(
        session.scalars(
            select(Customer.id).where(Customer.tenant_id == config.tenant_id)
        ).all()
    )
    new_customers: list[Customer] = []
    customers_existing = 0
    for item in fixture["customers"]:
        customer_id = UUID(item["id"])
        if customer_id in existing_customer_ids:
            customers_existing += 1
            continue
        new_customers.append(
            Customer(
                id=customer_id,
                tenant_id=config.tenant_id,
                name=item["name"],
                phone=item["phone"],
                email=item["email"],
                credit_limit=(
                    Decimal(item["credit_limit"])
                    if item["credit_limit"] is not None
                    else None
                ),
                payment_terms=item["payment_terms"],
                tier=item["tier"],
                sales_rep=item["sales_rep"],
                assigned_collector=(
                    UUID(item["assigned_collector"])
                    if item["assigned_collector"]
                    else None
                ),
                preferred_channel=item["preferred_channel"],
                contact_person=item["contact_person"],
                status=item["status"],
            )
        )
    if new_customers:
        session.add_all(new_customers)
        session.flush()

    existing_invoice_rows = session.execute(
        select(Invoice.id, Invoice.invoice_number).where(
            Invoice.tenant_id == config.tenant_id
        )
    ).all()
    existing_invoice_ids = {row[0] for row in existing_invoice_rows}
    existing_invoice_numbers = {row[1] for row in existing_invoice_rows}
    new_invoices: list[Invoice] = []
    invoices_existing = 0
    for item in fixture["invoices"]:
        invoice_id = UUID(item["id"])
        if invoice_id in existing_invoice_ids:
            invoices_existing += 1
            continue
        if item["invoice_number"] in existing_invoice_numbers:
            raise ValueError(
                f"Invoice number {item['invoice_number']} already exists in tenant "
                f"{config.tenant_id} with a different ID."
            )
        new_invoices.append(
            Invoice(
                id=invoice_id,
                tenant_id=config.tenant_id,
                customer_id=UUID(item["customer_id"]),
                invoice_number=item["invoice_number"],
                invoice_date=date.fromisoformat(item["invoice_date"]),
                due_date=date.fromisoformat(item["due_date"]),
                amount=Decimal(item["amount"]),
                paid_amount=Decimal(item["paid_amount"]),
                status=item["status"],
                dispute_reason=item["dispute_reason"],
                disputed_by=(
                    UUID(item["disputed_by"]) if item["disputed_by"] else None
                ),
                disputed_at=(
                    datetime.fromisoformat(item["disputed_at"])
                    if item["disputed_at"]
                    else None
                ),
            )
        )
    if new_invoices:
        session.add_all(new_invoices)
        session.flush()

    existing_payment_ids = set(
        session.scalars(
            select(Payment.id).where(Payment.tenant_id == config.tenant_id)
        ).all()
    )
    new_payments: list[Payment] = []
    payments_existing = 0
    for item in fixture["payments"]:
        payment_id = UUID(item["id"])
        if payment_id in existing_payment_ids:
            payments_existing += 1
            continue
        new_payments.append(
            Payment(
                id=payment_id,
                tenant_id=config.tenant_id,
                customer_id=UUID(item["customer_id"]),
                invoice_id=UUID(item["invoice_id"]),
                amount=Decimal(item["amount"]),
                payment_date=date.fromisoformat(item["payment_date"]),
                method=item["method"],
            )
        )
    if new_payments:
        session.add_all(new_payments)
        session.flush()

    existing_promise_ids = set(
        session.scalars(
            select(PromiseToPay.id).where(PromiseToPay.tenant_id == config.tenant_id)
        ).all()
    )
    new_promises: list[PromiseToPay] = []
    promises_existing = 0
    for item in fixture["promises_to_pay"]:
        promise_id = UUID(item["id"])
        if promise_id in existing_promise_ids:
            promises_existing += 1
            continue
        new_promises.append(
            PromiseToPay(
                id=promise_id,
                tenant_id=config.tenant_id,
                customer_id=UUID(item["customer_id"]),
                invoice_id=UUID(item["invoice_id"]),
                promised_amount=Decimal(item["promised_amount"]),
                promise_date=date.fromisoformat(item["promise_date"]),
                status=item["status"],
                recorded_by=UUID(item["recorded_by"]),
                resolved_at=(
                    datetime.fromisoformat(item["resolved_at"])
                    if item["resolved_at"]
                    else None
                ),
            )
        )
    if new_promises:
        session.add_all(new_promises)
        session.flush()

    if any(
        (
            tenant_created,
            users_created,
            new_customers,
            new_invoices,
            new_payments,
            new_promises,
        )
    ):
        access.insert(
            AuditLog,
            {
                "user_id": owner_user.id,
                "action": "demo.seed",
                "entity_type": "tenant",
                "entity_id": str(config.tenant_id),
                "before": None,
                "after": {
                    "synthetic": True,
                    "tenant_created": tenant_created,
                    "users_created": users_created,
                    "customers_created": len(new_customers),
                    "invoices_created": len(new_invoices),
                    "payments_created": len(new_payments),
                    "promises_created": len(new_promises),
                },
            },
        )

    return DemoSeedResult(
        tenant_id=config.tenant_id,
        tenant_created=tenant_created,
        users_created=users_created,
        users_existing=users_existing,
        settings_seeded=settings_seeded,
        customers_created=len(new_customers),
        customers_existing=customers_existing,
        invoices_created=len(new_invoices),
        invoices_existing=invoices_existing,
        payments_created=len(new_payments),
        payments_existing=payments_existing,
        promises_created=len(new_promises),
        promises_existing=promises_existing,
    )


def _parse_reference_date(value: str) -> date:
    return date.fromisoformat(value)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Seed a demo tenant, role accounts, default settings, and synthetic "
            "receivables data without overwriting existing records."
        )
    )
    parser.add_argument("--tenant-id", type=UUID, default=None)
    parser.add_argument("--tenant-name", type=str, default=None)
    parser.add_argument("--tenant-industry", type=str, default=None)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument(
        "--reference-date",
        type=_parse_reference_date,
        default=DEFAULT_REFERENCE_DATE,
    )
    parser.add_argument("--fixture", type=Path, default=None)
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    explicit_tenant_id = args.tenant_id is not None
    requested_tenant_id = args.tenant_id or DEFAULT_TENANT_ID
    fixture = load_or_generate_fixture(
        tenant_id=requested_tenant_id,
        seed=args.seed,
        reference_date=args.reference_date,
        fixture_path=args.fixture,
        explicit_tenant_id=explicit_tenant_id,
    )
    resolved_tenant_id = UUID(fixture["metadata"]["tenant_id"])
    config = resolve_demo_config(
        tenant_id=resolved_tenant_id,
        tenant_name=args.tenant_name,
        tenant_industry=args.tenant_industry,
    )

    with get_session_factory()() as session:
        result = seed_demo_data(session, config=config, fixture=fixture)
        session.commit()

    print(
        f"Demo seed complete for tenant {result.tenant_id} ({config.tenant_name}): "
        f"tenant_created={result.tenant_created}, "
        f"users(created={result.users_created}, existing={result.users_existing}), "
        f"settings_seeded={result.settings_seeded}, "
        f"customers(created={result.customers_created}, existing={result.customers_existing}), "
        f"invoices(created={result.invoices_created}, existing={result.invoices_existing}), "
        f"payments(created={result.payments_created}, existing={result.payments_existing}), "
        f"promises(created={result.promises_created}, existing={result.promises_existing})."
    )
    for user in config.users:
        print(f"  - {user.role.value}: {user.email}")


if __name__ == "__main__":
    main()
