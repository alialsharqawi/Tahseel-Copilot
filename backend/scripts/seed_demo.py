from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import json
import logging
import os
from pathlib import Path
import re
from typing import Any
from uuid import UUID, uuid5, NAMESPACE_URL

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from auth.permissions import Role
from auth.security import hash_password, validate_password_strength
from configuration.schemas import PolicyRuleCreate, TenantSettingsSchema
from configuration.service import TenantConfigurationService
from core.config import get_database_url, get_document_storage_dir
from core.risk import RiskScoreResult
from db.models import (
    AgentRun,
    AuditLog,
    Customer,
    CustomerNote,
    Document,
    DocumentChunk,
    DraftVersion,
    Invoice,
    Payment,
    PolicyRule,
    PromiseToPay,
    Recommendation,
    RiskScore,
    Tenant,
    TenantSettings,
    User,
)
from db.session import get_session_factory
from db.tenant_access import TenantContext, TenantScopedDataAccess
from services.document_storage import DocumentStorage
from services.embeddings import (
    EMBEDDING_MAX_TOKENS,
    EmbeddingError,
    MultilingualEmbeddingService,
    get_embedding_service,
)
from services.number_check import (
    KIND_NUMBER,
    ProvenanceEntry,
    SourcePointer,
    post_check,
    provenance_from_result,
)
from services.policy_documents import (
    chunk_policy_passages,
    parse_policy_document,
)
from services.risk import calculate_customer_risk_from_records
from scripts.generate_synthetic_data import (
    DEFAULT_REFERENCE_DATE,
    DEFAULT_SEED,
    DEFAULT_TENANT_ID,
    _uuid,
    generate_synthetic_data,
    validate_synthetic_data,
)

logger = logging.getLogger(__name__)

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
    policy_documents_created: int
    policy_documents_existing: int
    policy_rules_created: int
    policy_rules_existing: int
    risk_scores_created: int = 0
    risk_scores_existing: int = 0
    customer_notes_created: int = 0
    customer_notes_existing: int = 0
    recommendations_created: int = 0
    recommendations_existing: int = 0
    draft_versions_created: int = 0
    draft_versions_existing: int = 0


def resolve_data_dir(env: Mapping[str, str] | None = None) -> Path:
    """Resolve the shared data directory with an optional TAHSEEL_DATA_DIR override."""
    source_env = os.environ if env is None else env
    override = source_env.get("TAHSEEL_DATA_DIR", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "data"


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

    default_fixture_path = resolve_data_dir() / "demo" / "receivables.json"
    if (
        tenant_id == DEFAULT_TENANT_ID
        and seed == DEFAULT_SEED
        and reference_date == DEFAULT_REFERENCE_DATE
        and default_fixture_path.exists()
    ):
        fixture = json.loads(default_fixture_path.read_text(encoding="utf-8"))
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
) -> tuple[User, User, int, int]:
    """Insert missing demo users without overwriting existing user records."""
    created = 0
    existing = 0
    owner_user: User | None = None
    finance_manager_user: User | None = None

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
            elif spec.role is Role.FINANCE_MANAGER:
                finance_manager_user = by_id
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
            elif spec.role is Role.FINANCE_MANAGER:
                finance_manager_user = by_email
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
        elif spec.role is Role.FINANCE_MANAGER:
            finance_manager_user = user

    if owner_user is None:
        raise RuntimeError("Owner user could not be resolved during demo seeding.")
    if finance_manager_user is None:
        raise RuntimeError(
            "Finance Manager user could not be resolved during demo seeding."
        )

    session.flush()
    return owner_user, finance_manager_user, created, existing


_POLICY_TYPE_MAP = {
    "credit_policy": "credit_policy",
    "collection_policy": "collection_policy",
    "payment_terms": "payment_terms",
    "payment_procedure": "payment_terms",
    "account_procedure": "other",
    "communication_policy": "other",
    "collection_procedure": "collection_policy",
    "internal_procedure": "other",
    "template": "template",
    "contract": "contract",
}
_POLICY_EFFECTIVE_DATE = date(2026, 1, 1)


def _policy_document_id(tenant_id: UUID, filename: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"tahseel-demo:{tenant_id}:{filename}")


def _policy_rule_id(tenant_id: UUID, seed_key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"tahseel-demo-rule:{tenant_id}:{seed_key}")


def _seed_policy_documents(
    session: Session,
    *,
    access: TenantScopedDataAccess,
    owner_user: User,
    embeddings: MultilingualEmbeddingService,
    created_storage_paths: list[str],
) -> tuple[dict[str, Document], int, int]:
    """Load the approved synthetic corpus once and return it for rule seeding."""
    corpus_dir = resolve_data_dir() / "policies"
    created = 0
    existing = 0
    by_filename: dict[str, Document] = {}
    storage = DocumentStorage(get_document_storage_dir())

    for path in sorted(corpus_dir.glob("*.md")):
        if path.name == "README.md":
            continue
        content = path.read_bytes()
        document_type = "collection_policy"
        first_line = content.decode("utf-8-sig").splitlines()
        for line in first_line:
            if line.startswith("**Type:**"):
                raw_type = line.split("|", 1)[0].replace("**Type:**", "").strip()
                document_type = _POLICY_TYPE_MAP.get(raw_type, "other")
                break

        passages = parse_policy_document(path.name, content)
        chunks = chunk_policy_passages(
            passages,
            embeddings.passage_token_count,
            max_tokens=EMBEDDING_MAX_TOKENS,
            overlap_tokens=48,
        )
        found = access.list(
            Document,
            Document.name == path.name,
            Document.type == document_type,
            Document.effective_date == _POLICY_EFFECTIVE_DATE,
        )
        if found:
            by_filename[path.name] = found[0]
            existing_chunks = access.list(
                DocumentChunk,
                DocumentChunk.document_id == found[0].id,
            )
            existing_chunks_by_key = {
                (chunk.section, chunk.page, chunk.text): chunk
                for chunk in existing_chunks
            }
            chunks_to_embed = []
            for chunk in chunks:
                existing_chunk = existing_chunks_by_key.get(
                    (chunk.section, chunk.page, chunk.text)
                )
                if existing_chunk is None or existing_chunk.embedding is None:
                    chunks_to_embed.append((chunk, existing_chunk))
            if chunks_to_embed:
                vectors = embeddings.embed_passages(
                    [chunk.text for chunk, _ in chunks_to_embed]
                )
                for (chunk, existing_chunk), embedding in zip(
                    chunks_to_embed, vectors, strict=True
                ):
                    if existing_chunk is None:
                        access.insert(
                            DocumentChunk,
                            {
                                "document_id": found[0].id,
                                "policy_type": document_type,
                                "section": chunk.section,
                                "page": chunk.page,
                                "effective_date": _POLICY_EFFECTIVE_DATE,
                                "text": chunk.text,
                                "embedding": embedding,
                            },
                        )
                    elif not access.update(
                        DocumentChunk,
                        existing_chunk.id,
                        {"embedding": embedding},
                    ):
                        raise RuntimeError(
                            "Unable to backfill a policy chunk embedding."
                        )
            existing += 1
            continue

        vectors = embeddings.embed_passages([chunk.text for chunk in chunks])

        document_id = _policy_document_id(access.tenant_id, path.name)
        storage_path = storage.save(
            access.tenant_id,
            document_id,
            path.name,
            content,
            on_created=created_storage_paths.append,
        )
        try:
            document = access.insert(
                Document,
                {
                    "id": document_id,
                    "name": path.name,
                    "type": document_type,
                    "storage_path": storage_path,
                    "uploaded_by": owner_user.id,
                    "effective_date": _POLICY_EFFECTIVE_DATE,
                },
            )
            for chunk, embedding in zip(chunks, vectors, strict=True):
                access.insert(
                    DocumentChunk,
                    {
                        "document_id": document.id,
                        "policy_type": document_type,
                        "section": chunk.section,
                        "page": chunk.page,
                        "effective_date": _POLICY_EFFECTIVE_DATE,
                        "text": chunk.text,
                        "embedding": embedding,
                    },
                )
        except Exception:
            try:
                storage.delete(storage_path)
            except Exception:
                logger.exception(
                    "Unable to remove a policy source file after document seeding failed",
                    extra={"storage_path": storage_path},
                )
            raise
        by_filename[path.name] = document
        created += 1

    session.flush()
    return by_filename, created, existing


def _seed_policy_rules(
    *,
    access: TenantScopedDataAccess,
    owner_user: User,
    finance_manager_user: User,
    documents: Mapping[str, Document],
) -> tuple[int, int]:
    """Seed demo-only confirmed rules that reference existing tenant documents."""
    specs = (
        (
            "strategic-account-sales-coordination",
            "Demo strategic account sales coordination",
            "review_required",
            {"customer_tier": {"eq": "strategic"}},
            {"contact_assigned_sales_rep_first": True},
            "SD-009-strategic-accounts-en.md",
            "§9.1",
        ),
    )
    created = 0
    existing = 0
    for seed_key, name, rule_type, condition, outcome, filename, section in specs:
        document = documents.get(filename)
        if document is None:
            raise ValueError(f"Required demo policy document missing: {filename}")
        rule_id = _policy_rule_id(access.tenant_id, seed_key)
        found = access.get(PolicyRule, rule_id)
        if found is None:
            legacy_rules = access.list(
                PolicyRule,
                PolicyRule.name == name,
                PolicyRule.source_document_id == document.id,
            )
            found = legacy_rules[0] if legacy_rules else None
        if found is not None:
            existing += 1
            continue
        service = TenantConfigurationService(access)
        rule = service.create_policy_rule(
            owner_user.id,
            PolicyRuleCreate(
                name=name,
                rule_type=rule_type,
                condition=condition,
                outcome=outcome,
                source_document_id=document.id,
                source_section=section,
            ),
            record_id=rule_id,
        )
        service.confirm_policy_rule(finance_manager_user.id, rule.id)
        created += 1
    return created, existing


_DEMO_TONE_DEFAULTS: dict[str, str] = {
    "strategic": "formal",
    "regular": "friendly",
}

_DRAFT_FACTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "invoice_number": {"type": "string", "format": "identifier"},
        "balance": {"type": "string", "unit": "EGP"},
        "due_date": {"type": "string", "format": "date"},
        "report_date": {"type": "string", "format": "date"},
        "days_overdue": {"type": "integer", "unit": "days"},
    },
}

_REGULAR_NOTE_TEMPLATES: tuple[tuple[str, str, int], ...] = (
    (
        "collector",
        "تمت مراجعة كشف الحساب الاصطناعي مع قسم الحسابات؛ أكد العميل جدولة التحويل البنكي ضمن دورة المدفوعات القادمة. (Synthetic demo note)",
        4,
    ),
    (
        "call_outcome",
        "Call outcome (synthetic): Reached accounts payable contact; requested a copy of the delivery receipt before releasing the scheduled bank transfer.",
        9,
    ),
    (
        "collector",
        "أفاد مسؤول المشتريات أن مراجعة الفواتير المستحقة جارية لدى المدير المالي للعميل وسيتم التأكيد خلال الأسبوع. (Synthetic demo note)",
        6,
    ),
    (
        "call_outcome",
        "نتيجة مكالمة تجريبية: لم يرد مسؤول الحسابات على الاتصال الأول؛ تم إرسال تذكير متابعة وتسجيل موعد اتصال لاحق.",
        12,
    ),
    (
        "collector",
        "Synthetic collector note: Customer usually settles in two installments after monthly distributor reconciliation; follow up before month-end.",
        14,
    ),
    (
        "call_outcome",
        "Call outcome (synthetic): Accounts team confirmed invoice receipt and noted partial check processing is pending bank clearing.",
        5,
    ),
    (
        "collector",
        "ملاحظة تحصيل تجريبية: العميل طلب مطابقة رصيد الفواتير المفتوحة قبل اعتماد الدفعة المتبقية على الحساب.",
        11,
    ),
    (
        "call_outcome",
        "نتيجة مكالمة تجريبية: تم التواصل مع جهة الاتصال المسجلة وأفادت بتجهيز أمر الدفع للمراجعة الداخلية.",
        3,
    ),
)

_STRATEGIC_SALES_NOTE_TEMPLATES: tuple[tuple[str, str, int], ...] = (
    (
        "sales_rep",
        "Sales rep coordination (synthetic): Strategic distributor is finalizing Q4 restock volume; coordinate with the assigned sales rep before direct escalation.",
        3,
    ),
    (
        "sales_rep",
        "تنسيق مندوب المبيعات (بيانات تجريبية): الحساب الاستراتيجي بصدد تجديد خطة التوريد الفصلية؛ يُرجى التنسيق مع مندوب المبيعات قبل إرسال تذكير حازم.",
        5,
    ),
    (
        "sales_rep",
        "Sales rep note (synthetic): Joint account review scheduled with the strategic customer finance lead to align open invoices with upcoming orders.",
        8,
    ),
)


def _risk_score_id(tenant_id: UUID, customer_id: UUID) -> UUID:
    return uuid5(NAMESPACE_URL, f"tahseel-demo-risk:{tenant_id}:{customer_id}")


def _customer_note_id(tenant_id: UUID, seed_key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"tahseel-demo-note:{tenant_id}:{seed_key}")


def _agent_run_id(tenant_id: UUID, seed_key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"tahseel-demo-agent-run:{tenant_id}:{seed_key}")


def _recommendation_id(tenant_id: UUID, seed_key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"tahseel-demo-recommendation:{tenant_id}:{seed_key}")


def _draft_version_id(tenant_id: UUID, seed_key: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"tahseel-demo-draft:{tenant_id}:{seed_key}")


def _promise_created_at(
    item: Mapping[str, Any],
    *,
    invoice_date: date,
    reference_date: date,
) -> datetime:
    """Resolve a historical created_at strictly before promise_date and <= reference_date."""
    promise_date = date.fromisoformat(item["promise_date"])
    raw_created_at = item.get("created_at")
    if isinstance(raw_created_at, str) and raw_created_at.strip():
        parsed = datetime.fromisoformat(raw_created_at)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        if parsed.date() < promise_date and parsed.date() <= reference_date:
            return parsed

    latest_allowed = min(reference_date, promise_date - timedelta(days=1))
    candidate = max(invoice_date, latest_allowed - timedelta(days=2))
    if candidate >= promise_date:
        candidate = promise_date - timedelta(days=1)
    return datetime.combine(candidate, time(9, 0), tzinfo=timezone.utc)


def _risk_factors_payload(result: RiskScoreResult) -> dict[str, dict[str, int | str]]:
    return {
        factor.factor: {"points": factor.points, "detail": factor.detail}
        for factor in result.factors
    }


def _try_embed_passages(
    embeddings: MultilingualEmbeddingService,
    texts: list[str],
) -> list[list[float]] | None:
    if not texts:
        return []
    try:
        return embeddings.embed_passages(texts)
    except (EmbeddingError, OSError, RuntimeError, ValueError):
        logger.warning(
            "Embedding service unavailable during demo customer note seeding; "
            "continuing without note embeddings.",
            exc_info=True,
        )
        return None


def _seed_risk_scores(
    session: Session,
    *,
    tenant_id: UUID,
    customers: list[Customer],
    invoices_by_customer: Mapping[UUID, list[Invoice]],
    payments_by_customer: Mapping[UUID, list[Payment]],
    promises_by_customer: Mapping[UUID, list[PromiseToPay]],
    settings: TenantSettingsSchema,
    reference_date: date,
) -> tuple[dict[UUID, RiskScoreResult], int, int]:
    """Seed one initial RiskScore per demo customer without overwriting existing rows."""
    existing_customer_ids = set(
        session.scalars(
            select(RiskScore.customer_id).where(RiskScore.tenant_id == tenant_id)
        ).all()
    )
    calculated_at = datetime.combine(reference_date, time(12, 0), tzinfo=timezone.utc)
    risk_by_customer: dict[UUID, RiskScoreResult] = {}
    new_rows: list[RiskScore] = []
    existing = 0

    for customer in customers:
        result = calculate_customer_risk_from_records(
            customer_id=customer.id,
            invoices=list(invoices_by_customer.get(customer.id, [])),
            payments=list(payments_by_customer.get(customer.id, [])),
            promises=list(promises_by_customer.get(customer.id, [])),
            report_date=reference_date,
            settings=settings,
        )
        risk_by_customer[customer.id] = result
        if customer.id in existing_customer_ids:
            existing += 1
            continue
        new_rows.append(
            RiskScore(
                id=_risk_score_id(tenant_id, customer.id),
                tenant_id=tenant_id,
                customer_id=customer.id,
                score=result.score,
                level=result.level,
                factors=_risk_factors_payload(result),
                calculated_at=calculated_at,
            )
        )

    if new_rows:
        session.add_all(new_rows)
        session.flush()
    return risk_by_customer, len(new_rows), existing


def _customer_overdue_summary(
    invoices: list[Invoice],
    reference_date: date,
) -> tuple[Decimal, int, list[Invoice]]:
    overdue_invoices = [
        invoice
        for invoice in invoices
        if invoice.status == "open"
        and invoice.amount > invoice.paid_amount
        and invoice.due_date < reference_date
    ]
    exposure = sum(
        (invoice.amount - invoice.paid_amount for invoice in overdue_invoices),
        Decimal("0.00"),
    )
    max_days = max(
        ((reference_date - invoice.due_date).days for invoice in overdue_invoices),
        default=0,
    )
    return exposure, max_days, overdue_invoices


def _seed_customer_notes(
    session: Session,
    *,
    tenant_id: UUID,
    customers: list[Customer],
    invoices_by_customer: Mapping[UUID, list[Invoice]],
    risk_by_customer: Mapping[UUID, RiskScoreResult],
    owner_user: User,
    finance_manager_user: User,
    embeddings: MultilingualEmbeddingService,
    reference_date: date,
) -> tuple[int, int]:
    """Seed realistic bilingual notes for top ~15 demo customers, degrading gracefully."""
    ranked: list[tuple[Decimal, int, str, Customer]] = []
    for customer in customers:
        exposure, _max_days, _overdue = _customer_overdue_summary(
            list(invoices_by_customer.get(customer.id, [])),
            reference_date,
        )
        score = (
            risk_by_customer[customer.id].score
            if customer.id in risk_by_customer
            else 0
        )
        ranked.append((exposure, score, customer.name, customer))

    ranked.sort(key=lambda item: (-item[0], -item[1], item[2], str(item[3].id)))
    selected: list[Customer] = [item[3] for item in ranked[:15]]
    selected_ids = {customer.id for customer in selected}

    # Guarantee at least two strategic customers are included for sales_rep notes.
    strategic_in_selected = sum(c.tier == "strategic" for c in selected)
    if strategic_in_selected < 2:
        for _exp, _score, _name, customer in ranked[15:]:
            if customer.tier == "strategic" and customer.id not in selected_ids:
                if selected:
                    removed = selected.pop()
                    selected_ids.remove(removed.id)
                selected.append(customer)
                selected_ids.add(customer.id)
                strategic_in_selected += 1
                if strategic_in_selected >= 2:
                    break

    note_specs: list[tuple[UUID, UUID, str, str, UUID, datetime]] = []
    strategic_slot = 0
    for idx, customer in enumerate(selected):
        collector_author_id = customer.assigned_collector or owner_user.id
        note_type, text, days_ago = _REGULAR_NOTE_TEMPLATES[
            idx % len(_REGULAR_NOTE_TEMPLATES)
        ]
        note_id = _customer_note_id(tenant_id, f"primary:{customer.id}")
        created_at = datetime.combine(
            reference_date - timedelta(days=days_ago),
            time(10, 30),
            tzinfo=timezone.utc,
        )
        note_specs.append(
            (note_id, customer.id, note_type, text, collector_author_id, created_at)
        )

        if customer.tier == "strategic":
            s_type, s_text, s_days_ago = _STRATEGIC_SALES_NOTE_TEMPLATES[
                strategic_slot % len(_STRATEGIC_SALES_NOTE_TEMPLATES)
            ]
            strategic_slot += 1
            s_note_id = _customer_note_id(tenant_id, f"sales:{customer.id}")
            s_created_at = datetime.combine(
                reference_date - timedelta(days=s_days_ago),
                time(11, 15),
                tzinfo=timezone.utc,
            )
            note_specs.append(
                (
                    s_note_id,
                    customer.id,
                    s_type,
                    s_text,
                    finance_manager_user.id,
                    s_created_at,
                )
            )

    existing_notes = {
        note.id: note
        for note in session.scalars(
            select(CustomerNote).where(CustomerNote.tenant_id == tenant_id)
        ).all()
    }

    to_create: list[tuple[UUID, UUID, str, str, UUID, datetime]] = []
    to_backfill: list[CustomerNote] = []
    existing_count = 0
    for spec in note_specs:
        note_id = spec[0]
        existing_note = existing_notes.get(note_id)
        if existing_note is not None:
            existing_count += 1
            if existing_note.deleted_at is None and existing_note.embedding is None:
                to_backfill.append(existing_note)
            continue
        to_create.append(spec)

    texts_to_embed = [spec[3] for spec in to_create] + [
        note.text for note in to_backfill
    ]
    vectors = _try_embed_passages(embeddings, texts_to_embed)

    new_notes: list[CustomerNote] = []
    for idx, (
        note_id,
        customer_id,
        note_type,
        text,
        author_id,
        created_at,
    ) in enumerate(to_create):
        vector = vectors[idx] if vectors is not None else None
        new_notes.append(
            CustomerNote(
                id=note_id,
                tenant_id=tenant_id,
                customer_id=customer_id,
                note_type=note_type,
                text=text,
                embedding=vector,
                author_id=author_id,
                source="ui",
                created_at=created_at,
            )
        )

    if vectors is not None:
        offset = len(to_create)
        for idx, note in enumerate(to_backfill):
            note.embedding = vectors[offset + idx]

    if new_notes or (vectors is not None and to_backfill):
        if new_notes:
            session.add_all(new_notes)
        session.flush()

    return len(new_notes), existing_count


def _draft_provenance(
    *,
    invoice_number: str,
    balance: Decimal,
    due_date: date,
    days_overdue: int,
    report_date: date,
) -> list[ProvenanceEntry]:
    balance_str = format(balance, "f")
    provenance = provenance_from_result(
        tool_call_id="demo-seed-receivables",
        tool_name="calculate_receivables",
        output={
            "invoice_number": invoice_number,
            "balance": balance_str,
            "due_date": due_date.isoformat(),
            "report_date": report_date.isoformat(),
            "days_overdue": days_overdue,
        },
        output_schema=_DRAFT_FACTS_SCHEMA,
    )
    balance_source = SourcePointer(
        "demo-seed-receivables", "calculate_receivables", "/balance"
    )
    for unit in ("le", "جنيه", "جنيها", "ج.م"):
        provenance.append(
            ProvenanceEntry(
                kind=KIND_NUMBER,
                normalized=balance_str,
                unit=unit,
                source_pointer=balance_source,
            )
        )
    days_source = SourcePointer(
        "demo-seed-receivables", "calculate_receivables", "/days_overdue"
    )
    for unit in ("day", "يوم", "أيام"):
        provenance.append(
            ProvenanceEntry(
                kind=KIND_NUMBER,
                normalized=str(days_overdue),
                unit=unit,
                source_pointer=days_source,
            )
        )
    return provenance


def _build_arabic_demo_draft(
    *,
    scenario: str,
    invoice_number: str,
    balance: Decimal,
    due_date: date,
    days_overdue: int,
) -> str:
    balance_text = format(balance, "f")
    due_text = due_date.isoformat()
    if scenario == "regular_whatsapp":
        return (
            "مرحبًا فريق الحسابات، هذا تذكير تجريبي اصطناعي ودي بخصوص الفاتورة "
            f"{invoice_number} بمبلغ متبقٍ قدره {balance_text} جنيه، والتي كان موعد "
            f"استحقاقها في {due_text} (متأخرة {days_overdue} يوم). نرجو مشاركتنا "
            "بموعد السداد المتوقع أو إبلاغنا إذا كنتم بحاجة لمراجعة أي تفصيل. "
            "شكرًا لتعاونكم."
        )
    if scenario == "manager_escalation":
        return (
            "السادة فريق الحسابات المحترمين، نود لفت عنايتكم (ضمن بيانات العرض "
            f"التجريبي الاصطناعي) إلى أن الفاتورة {invoice_number} بمبلغ متبقٍ قدره "
            f"{balance_text} جنيه لا تزال مستحقة منذ تاريخ {due_text} "
            f"(متأخرة {days_overdue} يوم). يرجى تأكيد حالة السداد أو تزويدنا بتاريخ "
            "تحويل مؤكد، أو التواصل معنا لمراجعة الحساب. مع التحية."
        )
    if scenario == "strategic_sales_rep":
        return (
            "السادة فريق الحسابات المحترمين، وفقًا لسجلات العرض التجريبي الاصطناعي، "
            f"نود التنسيق معكم ومع مسؤول المبيعات بخصوص الفاتورة {invoice_number} "
            f"بمبلغ متبقٍ قدره {balance_text} جنيه، والمستحقة بتاريخ {due_text} "
            f"(متأخرة {days_overdue} يوم). نقدر إفادتنا بموعد السداد المتوقع أو أي "
            "ملاحظات لمراجعتها معكم. مع خالص التحية."
        )
    return (
        "مرحبًا فريق الحسابات، متابعةً لمحاولتنا التواصل (ضمن العرض التجريبي "
        f"الاصطناعي)، نذكركم بلطف بالفاتورة {invoice_number} بمبلغ متبقٍ قدره "
        f"{balance_text} جنيه، والتي استحقت في {due_text} "
        f"(متأخرة {days_overdue} يوم). يسعدنا تواصلكم لتأكيد موعد السداد المناسب "
        "لكم. مع الشكر."
    )


def _seed_recommendations_and_drafts(
    session: Session,
    *,
    tenant_id: UUID,
    customers: list[Customer],
    invoices_by_customer: Mapping[UUID, list[Invoice]],
    risk_by_customer: Mapping[UUID, RiskScoreResult],
    owner_user: User,
    finance_manager_user: User,
    reference_date: date,
) -> tuple[int, int, int, int]:
    """Seed 4 realistic recommendations with valid AgentRun and Arabic DraftVersion rows."""
    candidates: list[tuple[Customer, Decimal, int, list[Invoice], RiskScoreResult]] = []
    for customer in customers:
        exposure, max_days, overdue_invoices = _customer_overdue_summary(
            list(invoices_by_customer.get(customer.id, [])),
            reference_date,
        )
        if not overdue_invoices:
            continue
        overdue_invoices.sort(
            key=lambda inv: (
                inv.due_date,
                -(inv.amount - inv.paid_amount),
                inv.invoice_number,
            )
        )
        risk = risk_by_customer[customer.id]
        candidates.append((customer, exposure, max_days, overdue_invoices, risk))

    candidates.sort(key=lambda row: (-row[1], -row[2], row[0].name, str(row[0].id)))

    used_customer_ids: set[UUID] = set()

    def pick(
        predicate,
    ) -> tuple[Customer, Decimal, int, list[Invoice], RiskScoreResult] | None:
        for row in candidates:
            if row[0].id in used_customer_ids:
                continue
            if predicate(row):
                used_customer_ids.add(row[0].id)
                return row
        return None

    # 1. Pending regular WhatsApp reminder (1..30 days overdue, requires_manager_review=False).
    regular_wa = pick(
        lambda r: r[0].tier == "regular"
        and r[2] <= 30
        and r[0].preferred_channel == "whatsapp"
    ) or pick(lambda r: r[0].tier == "regular" and r[2] <= 30)

    # 2. Pending manager-review escalation (regular, > 30 days overdue, prefer >= 90 or HIGH/CRITICAL).
    escalation = pick(
        lambda r: r[0].tier == "regular"
        and (r[2] >= 90 or r[4].level in ("HIGH", "CRITICAL"))
    ) or pick(lambda r: r[0].tier == "regular" and r[2] > 30)

    # 3. Pending strategic TALK_TO_SALES_REP (strategic account with overdue balance).
    strategic_rec = pick(lambda r: r[0].tier == "strategic" and r[2] > 30) or pick(
        lambda r: r[0].tier == "strategic"
    )

    # 4. Pending regular call follow-up (1..30 days overdue, requires_manager_review=False).
    regular_call = pick(
        lambda r: r[0].tier == "regular"
        and r[2] <= 30
        and r[0].preferred_channel == "call"
    ) or pick(lambda r: r[0].tier == "regular" and r[2] <= 30)

    specs: list[
        tuple[
            str,
            str,
            tuple[Customer, Decimal, int, list[Invoice], RiskScoreResult],
            str,
            str,
            bool,
            list[dict[str, Any]],
        ]
    ] = []
    if regular_wa is not None:
        specs.append(
            (
                "pending-regular-whatsapp",
                "regular_whatsapp",
                regular_wa,
                "WHATSAPP",
                "friendly",
                False,
                [
                    {
                        "document": "SD-019-friendly-reminder-template.md",
                        "section": "§19.1",
                        "page": None,
                    }
                ],
            )
        )
    if escalation is not None:
        specs.append(
            (
                "pending-manager-escalation",
                "manager_escalation",
                escalation,
                "ESCALATE_TO_MANAGER",
                "firm",
                True,
                [
                    {
                        "document": "SD-003-escalation-30-days-ar.md",
                        "section": "§3.1",
                        "page": None,
                    },
                    {
                        "document": "SD-020-firm-reminder-template.md",
                        "section": "§20.1",
                        "page": None,
                    },
                ],
            )
        )
    if strategic_rec is not None:
        specs.append(
            (
                "pending-strategic-sales-rep",
                "strategic_sales_rep",
                strategic_rec,
                "TALK_TO_SALES_REP",
                "formal",
                True,
                [
                    {
                        "document": "SD-009-strategic-accounts-en.md",
                        "section": "§9.1",
                        "page": None,
                    },
                    {
                        "document": "SD-018-formal-reminder-template.md",
                        "section": "§18.1",
                        "page": None,
                    },
                ],
            )
        )
    if regular_call is not None:
        specs.append(
            (
                "pending-regular-call",
                "regular_call",
                regular_call,
                "CALL",
                "friendly",
                False,
                [
                    {
                        "document": "SD-019-friendly-reminder-template.md",
                        "section": "§19.1",
                        "page": None,
                    }
                ],
            )
        )

    existing_run_ids = set(
        session.scalars(
            select(AgentRun.id).where(AgentRun.tenant_id == tenant_id)
        ).all()
    )
    existing_rec_ids = set(
        session.scalars(
            select(Recommendation.id).where(Recommendation.tenant_id == tenant_id)
        ).all()
    )
    existing_draft_ids = set(
        session.scalars(
            select(DraftVersion.id).where(DraftVersion.tenant_id == tenant_id)
        ).all()
    )

    recs_created = 0
    recs_existing = 0
    drafts_created = 0
    drafts_existing = 0

    for offset, (
        seed_key,
        scenario,
        (customer, _exposure, _max_days, overdue_invoices, risk),
        action,
        tone,
        needs_review,
        citations,
    ) in enumerate(specs):
        rec_id = _recommendation_id(tenant_id, seed_key)
        run_id = _agent_run_id(tenant_id, seed_key)
        draft_id = _draft_version_id(tenant_id, seed_key)

        if rec_id in existing_rec_ids:
            recs_existing += 1
            if draft_id in existing_draft_ids:
                drafts_existing += 1
            continue

        invoice = overdue_invoices[0]
        balance = (invoice.amount - invoice.paid_amount).quantize(Decimal("0.01"))
        days_overdue = (reference_date - invoice.due_date).days
        actor_id = customer.assigned_collector or (
            finance_manager_user.id if needs_review else owner_user.id
        )

        draft_text = _build_arabic_demo_draft(
            scenario=scenario,
            invoice_number=invoice.invoice_number,
            balance=balance,
            due_date=invoice.due_date,
            days_overdue=days_overdue,
        )
        check = post_check(
            draft_text,
            _draft_provenance(
                invoice_number=invoice.invoice_number,
                balance=balance,
                due_date=invoice.due_date,
                days_overdue=days_overdue,
                report_date=reference_date,
            ),
        )
        if not check.passed:
            raise RuntimeError(
                f"Seeded demo draft failed number_check for {seed_key}: "
                f"{check.unmatched_values()}"
            )

        event_time = datetime.combine(
            reference_date,
            time(13, offset * 10),
            tzinfo=timezone.utc,
        )

        if run_id not in existing_run_ids:
            session.add(
                AgentRun(
                    id=run_id,
                    tenant_id=tenant_id,
                    user_id=actor_id,
                    run_type="recommendation",
                    input={
                        "customer_id": str(customer.id),
                        "invoice_id": str(invoice.id),
                        "report_date": reference_date.isoformat(),
                        "synthetic_seed": True,
                    },
                    output={
                        "action": action,
                        "requires_manager_review": needs_review,
                        "invoice_number": invoice.invoice_number,
                        "number_check": "passed",
                    },
                    tools_used=[
                        "get_customer_summary",
                        "get_customer_risk",
                        "retrieve_policy",
                    ],
                    status="completed",
                    model="synthetic-demo-seed",
                    prompt_tokens=0,
                    completion_tokens=0,
                    cost_estimate=Decimal("0"),
                    latency_ms=0,
                    created_at=event_time,
                )
            )
            session.flush()

        reasons = [
            (
                f"Invoice {invoice.invoice_number} has {format(balance, 'f')} EGP "
                f"overdue by {days_overdue} days (due {invoice.due_date.isoformat()})."
            ),
            f"Customer risk score is {risk.score}/100 ({risk.level}).",
        ]
        if customer.tier == "strategic":
            reasons.append(
                "Strategic account requires sales representative coordination before direct outreach (SD-009 §9.1)."
            )
        elif needs_review:
            reasons.append(
                "Account exceeds the 30-day Finance Manager review threshold (SD-003 §3.1)."
            )

        session.add(
            Recommendation(
                id=rec_id,
                tenant_id=tenant_id,
                customer_id=customer.id,
                agent_run_id=run_id,
                action=action,
                reasons=reasons,
                citations=citations,
                requires_manager_review=needs_review,
                status="pending",
                decided_by=None,
                decided_at=None,
                decision_reason=None,
                created_at=event_time + timedelta(seconds=5),
            )
        )
        session.flush()
        recs_created += 1

        if draft_id in existing_draft_ids:
            drafts_existing += 1
        else:
            session.add(
                DraftVersion(
                    id=draft_id,
                    tenant_id=tenant_id,
                    recommendation_id=rec_id,
                    tone=tone,
                    original_text=draft_text,
                    edited_text=None,
                    edit_reason=None,
                    check_result=check.persistable(),
                    created_by=actor_id,
                    created_at=event_time + timedelta(seconds=10),
                )
            )
            session.flush()
            drafts_created += 1

    return recs_created, recs_existing, drafts_created, drafts_existing


def seed_demo_data(
    session: Session,
    *,
    config: DemoConfig,
    fixture: dict[str, Any],
    embeddings: MultilingualEmbeddingService | None = None,
    created_policy_storage_paths: list[str] | None = None,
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

    reference_date = date.fromisoformat(fixture["metadata"]["reference_date"])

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

    (
        owner_user,
        finance_manager_user,
        users_created,
        users_existing,
    ) = _upsert_demo_users(session, config)

    access = TenantScopedDataAccess(session, TenantContext(config.tenant_id))
    config_service = TenantConfigurationService(access)
    settings_existed = access.get(TenantSettings, config.tenant_id) is not None
    settings_record = config_service.seed_default_settings(
        config.tenant_id,
        owner_user.id,
    )
    settings_seeded = not settings_existed
    if settings_seeded or settings_record.settings.get("tone_defaults_by_tier") is None:
        demo_settings = TenantSettingsSchema.model_validate(
            {
                **settings_record.settings,
                "tone_defaults_by_tier": dict(_DEMO_TONE_DEFAULTS),
            }
        )
        settings_record = config_service.put_settings(
            config.tenant_id,
            owner_user.id,
            demo_settings,
        )
    validated_settings = TenantSettingsSchema.model_validate(settings_record.settings)

    policy_embeddings = embeddings or get_embedding_service()
    storage_paths = (
        created_policy_storage_paths if created_policy_storage_paths is not None else []
    )
    policy_documents, policy_documents_created, policy_documents_existing = (
        _seed_policy_documents(
            session,
            access=access,
            owner_user=owner_user,
            embeddings=policy_embeddings,
            created_storage_paths=storage_paths,
        )
    )
    policy_rules_created, policy_rules_existing = _seed_policy_rules(
        access=access,
        owner_user=owner_user,
        finance_manager_user=finance_manager_user,
        documents=policy_documents,
    )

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
    fixture_invoice_dates: dict[UUID, date] = {}
    new_invoices: list[Invoice] = []
    invoices_existing = 0
    for item in fixture["invoices"]:
        invoice_id = UUID(item["id"])
        invoice_date = date.fromisoformat(item["invoice_date"])
        fixture_invoice_dates[invoice_id] = invoice_date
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
                invoice_date=invoice_date,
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
        invoice_id = UUID(item["invoice_id"])
        created_at = _promise_created_at(
            item,
            invoice_date=fixture_invoice_dates[invoice_id],
            reference_date=reference_date,
        )
        new_promises.append(
            PromiseToPay(
                id=promise_id,
                tenant_id=config.tenant_id,
                customer_id=UUID(item["customer_id"]),
                invoice_id=invoice_id,
                promised_amount=Decimal(item["promised_amount"]),
                promise_date=date.fromisoformat(item["promise_date"]),
                status=item["status"],
                source="import",
                recorded_by=UUID(item["recorded_by"]),
                created_at=created_at,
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

    tenant_customers = list(
        session.scalars(
            select(Customer).where(Customer.tenant_id == config.tenant_id)
        ).all()
    )
    invoices_by_customer: dict[UUID, list[Invoice]] = {}
    for inv in session.scalars(
        select(Invoice).where(Invoice.tenant_id == config.tenant_id)
    ).all():
        invoices_by_customer.setdefault(inv.customer_id, []).append(inv)
    payments_by_customer: dict[UUID, list[Payment]] = {}
    for pay in session.scalars(
        select(Payment).where(Payment.tenant_id == config.tenant_id)
    ).all():
        payments_by_customer.setdefault(pay.customer_id, []).append(pay)
    promises_by_customer: dict[UUID, list[PromiseToPay]] = {}
    for prom in session.scalars(
        select(PromiseToPay).where(
            PromiseToPay.tenant_id == config.tenant_id,
            PromiseToPay.deleted_at.is_(None),
        )
    ).all():
        promises_by_customer.setdefault(prom.customer_id, []).append(prom)

    risk_by_customer, risk_scores_created, risk_scores_existing = _seed_risk_scores(
        session,
        tenant_id=config.tenant_id,
        customers=tenant_customers,
        invoices_by_customer=invoices_by_customer,
        payments_by_customer=payments_by_customer,
        promises_by_customer=promises_by_customer,
        settings=validated_settings,
        reference_date=reference_date,
    )
    customer_notes_created, customer_notes_existing = _seed_customer_notes(
        session,
        tenant_id=config.tenant_id,
        customers=tenant_customers,
        invoices_by_customer=invoices_by_customer,
        risk_by_customer=risk_by_customer,
        owner_user=owner_user,
        finance_manager_user=finance_manager_user,
        embeddings=policy_embeddings,
        reference_date=reference_date,
    )
    (
        recommendations_created,
        recommendations_existing,
        draft_versions_created,
        draft_versions_existing,
    ) = _seed_recommendations_and_drafts(
        session,
        tenant_id=config.tenant_id,
        customers=tenant_customers,
        invoices_by_customer=invoices_by_customer,
        risk_by_customer=risk_by_customer,
        owner_user=owner_user,
        finance_manager_user=finance_manager_user,
        reference_date=reference_date,
    )

    if any(
        (
            tenant_created,
            users_created,
            new_customers,
            new_invoices,
            new_payments,
            new_promises,
            risk_scores_created,
            customer_notes_created,
            recommendations_created,
            draft_versions_created,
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
                    "risk_scores_created": risk_scores_created,
                    "customer_notes_created": customer_notes_created,
                    "recommendations_created": recommendations_created,
                    "draft_versions_created": draft_versions_created,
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
        policy_documents_created=policy_documents_created,
        policy_documents_existing=policy_documents_existing,
        policy_rules_created=policy_rules_created,
        policy_rules_existing=policy_rules_existing,
        risk_scores_created=risk_scores_created,
        risk_scores_existing=risk_scores_existing,
        customer_notes_created=customer_notes_created,
        customer_notes_existing=customer_notes_existing,
        recommendations_created=recommendations_created,
        recommendations_existing=recommendations_existing,
        draft_versions_created=draft_versions_created,
        draft_versions_existing=draft_versions_existing,
    )


def _seed_demo_and_commit(
    session: Session,
    *,
    config: DemoConfig,
    fixture: dict[str, Any],
) -> DemoSeedResult:
    """Commit a complete demo seed and compensate for failed file writes."""
    created_storage_paths: list[str] = []
    storage = DocumentStorage(get_document_storage_dir())
    try:
        result = seed_demo_data(
            session,
            config=config,
            fixture=fixture,
            created_policy_storage_paths=created_storage_paths,
        )
        session.commit()
        return result
    except Exception:
        try:
            session.rollback()
        except Exception:
            logger.exception("Unable to roll back the failed demo seed transaction.")
        for storage_path in created_storage_paths:
            try:
                storage.delete(storage_path)
            except Exception:
                logger.exception(
                    "Unable to remove a policy source file after demo seeding failed",
                    extra={"storage_path": storage_path},
                )
        raise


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

    with get_session_factory(get_database_url())() as session:
        result = _seed_demo_and_commit(session, config=config, fixture=fixture)

    print(
        f"Demo seed complete for tenant {result.tenant_id} ({config.tenant_name}): "
        f"tenant_created={result.tenant_created}, "
        f"users(created={result.users_created}, existing={result.users_existing}), "
        f"settings_seeded={result.settings_seeded}, "
        f"policy_documents(created={result.policy_documents_created}, existing={result.policy_documents_existing}), "
        f"policy_rules(created={result.policy_rules_created}, existing={result.policy_rules_existing}), "
        f"customers(created={result.customers_created}, existing={result.customers_existing}), "
        f"invoices(created={result.invoices_created}, existing={result.invoices_existing}), "
        f"payments(created={result.payments_created}, existing={result.payments_existing}), "
        f"promises(created={result.promises_created}, existing={result.promises_existing}), "
        f"risk_scores(created={result.risk_scores_created}, existing={result.risk_scores_existing}), "
        f"customer_notes(created={result.customer_notes_created}, existing={result.customer_notes_existing}), "
        f"recommendations(created={result.recommendations_created}, existing={result.recommendations_existing}), "
        f"draft_versions(created={result.draft_versions_created}, existing={result.draft_versions_existing})."
    )
    for user in config.users:
        print(f"  - {user.role.value}: {user.email}")


if __name__ == "__main__":
    main()
