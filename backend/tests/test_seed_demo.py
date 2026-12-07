from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from api.v1.dashboard import get_executive_dashboard
from api.v1.risk import _response as risk_score_response
from auth.permissions import Role
from auth.security import verify_password
from configuration.schemas import PolicyRuleUpdate, TenantSettingsSchema
from configuration.service import TenantConfigurationService, _section_matches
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
from db.tenant_access import TenantContext, TenantScopedDataAccess
from services.embeddings import (
    EMBEDDING_DIMENSION,
    EMBEDDING_MAX_TOKENS,
    EmbeddingError,
)
from services.document_storage import DocumentStorage
from services.policy_documents import chunk_policy_passages, parse_policy_document
from scripts.generate_synthetic_data import (
    DEFAULT_REFERENCE_DATE,
    DEFAULT_SEED,
    DEFAULT_TENANT_ID,
    generate_synthetic_data,
)
import scripts.seed_defaults as seed_defaults_module
import scripts.seed_demo as seed_demo_module
from scripts.seed_demo import (
    _policy_document_id,
    _promise_created_at,
    _seed_customer_notes,
    _seed_demo_and_commit,
    _seed_policy_documents,
    _seed_recommendations_and_drafts,
    load_or_generate_fixture,
    resolve_data_dir,
    resolve_demo_config,
    seed_demo_data,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = BACKEND_DIR / "alembic.ini"


class FixedSeedEmbeddings:
    def passage_token_count(self, text: str) -> int:
        return len(text.split())

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (EMBEDDING_DIMENSION - 1) for _ in passages]


class SeedTransactionSession:
    def __init__(self, *, fail_commit: bool = False) -> None:
        self.fail_commit = fail_commit
        self.commits = 0
        self.rollbacks = 0

    def flush(self) -> None:
        pass

    def commit(self) -> None:
        self.commits += 1
        if self.fail_commit:
            raise RuntimeError("commit failed")

    def rollback(self) -> None:
        self.rollbacks += 1


class SeedPolicyAccess:
    def __init__(
        self,
        tenant_id,
        *,
        existing_document=None,
        existing_chunks=None,
    ) -> None:
        self.tenant_id = tenant_id
        self.existing_document = existing_document
        self.existing_chunks = existing_chunks or []
        self.document_queries = 0
        self.inserted: list[tuple[type, dict]] = []
        self.updated: list[tuple[type, object, dict]] = []

    def list(self, model, *conditions, **kwargs):
        if model is Document:
            self.document_queries += 1
            if self.document_queries == 1 and self.existing_document is not None:
                return [self.existing_document]
        elif (
            model is DocumentChunk
            and self.existing_document is not None
            and self.document_queries == 1
        ):
            return self.existing_chunks
        return []

    def insert(self, model, values):
        self.inserted.append((model, values))
        return SimpleNamespace(id=values.get("id", uuid4()))

    def update(self, model, record_id, values):
        self.updated.append((model, record_id, values))
        return True


def _insert_policy_corpus_for_test(
    session,
    *,
    tenant_id,
    created_storage_paths,
    existing_document=None,
):
    return _seed_policy_documents(
        session,
        access=SeedPolicyAccess(tenant_id, existing_document=existing_document),
        owner_user=SimpleNamespace(id=uuid4()),
        embeddings=FixedSeedEmbeddings(),
        created_storage_paths=created_storage_paths,
    )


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


def test_seed_failure_removes_all_new_policy_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "documents"
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_root))
    tenant_id = uuid4()
    created_paths: list[str] = []

    def fail_after_seeding_documents(
        session,
        *,
        config,
        fixture,
        created_policy_storage_paths,
    ):
        _insert_policy_corpus_for_test(
            session,
            tenant_id=tenant_id,
            created_storage_paths=created_policy_storage_paths,
        )
        created_paths.extend(created_policy_storage_paths)
        raise RuntimeError("later seed operation failed")

    monkeypatch.setattr(
        seed_demo_module,
        "seed_demo_data",
        fail_after_seeding_documents,
    )
    session = SeedTransactionSession()

    with pytest.raises(RuntimeError, match="later seed operation failed"):
        _seed_demo_and_commit(session, config=None, fixture={})

    assert len(created_paths) == 20
    assert session.commits == 0
    assert session.rollbacks == 1
    assert list(storage_root.rglob("*.md")) == []


def test_commit_failure_removes_all_new_policy_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "documents"
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_root))
    tenant_id = uuid4()
    created_paths: list[str] = []

    def seed_policy_documents(
        session,
        *,
        config,
        fixture,
        created_policy_storage_paths,
    ):
        _insert_policy_corpus_for_test(
            session,
            tenant_id=tenant_id,
            created_storage_paths=created_policy_storage_paths,
        )
        created_paths.extend(created_policy_storage_paths)
        return SimpleNamespace()

    monkeypatch.setattr(seed_demo_module, "seed_demo_data", seed_policy_documents)
    session = SeedTransactionSession(fail_commit=True)

    with pytest.raises(RuntimeError, match="commit failed"):
        _seed_demo_and_commit(session, config=None, fixture={})

    assert len(created_paths) == 20
    assert session.commits == 1
    assert session.rollbacks == 1
    assert list(storage_root.rglob("*.md")) == []


def test_cleanup_failure_is_logged_without_masking_seed_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "documents"
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_root))
    tenant_id = uuid4()
    attempted_deletes: list[str] = []

    def fail_delete(self, storage_path: str) -> None:
        attempted_deletes.append(storage_path)
        raise OSError("simulated cleanup failure")

    def fail_after_seeding_documents(
        session,
        *,
        config,
        fixture,
        created_policy_storage_paths,
    ):
        _insert_policy_corpus_for_test(
            session,
            tenant_id=tenant_id,
            created_storage_paths=created_policy_storage_paths,
        )
        raise RuntimeError("original seed failure")

    monkeypatch.setattr(DocumentStorage, "delete", fail_delete)
    monkeypatch.setattr(
        seed_demo_module,
        "seed_demo_data",
        fail_after_seeding_documents,
    )
    seed_logger = Mock()
    monkeypatch.setattr(seed_demo_module, "logger", seed_logger)

    with pytest.raises(RuntimeError, match="original seed failure"):
        _seed_demo_and_commit(
            SeedTransactionSession(),
            config=None,
            fixture={},
        )

    assert len(attempted_deletes) == 20
    assert seed_logger.exception.call_count == 20
    assert any(
        "Unable to remove a policy source file after demo seeding failed"
        in call.args[0]
        for call in seed_logger.exception.call_args_list
    )


def test_seed_failure_preserves_pre_existing_policy_file(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "documents"
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_root))
    tenant_id = uuid4()
    existing_document_id = _policy_document_id(
        tenant_id,
        "SD-001-standard-account-terms.md",
    )
    storage = DocumentStorage(storage_root)
    existing_path = storage.save(
        tenant_id,
        existing_document_id,
        "SD-001-standard-account-terms.md",
        b"existing source",
    )
    existing_document = SimpleNamespace(id=existing_document_id)
    created_paths: list[str] = []

    def fail_after_seeding_documents(
        session,
        *,
        config,
        fixture,
        created_policy_storage_paths,
    ):
        result = _insert_policy_corpus_for_test(
            session,
            tenant_id=tenant_id,
            created_storage_paths=created_policy_storage_paths,
            existing_document=existing_document,
        )
        assert result[1:] == (19, 1)
        created_paths.extend(created_policy_storage_paths)
        raise RuntimeError("later seed operation failed")

    monkeypatch.setattr(
        seed_demo_module,
        "seed_demo_data",
        fail_after_seeding_documents,
    )

    with pytest.raises(RuntimeError, match="later seed operation failed"):
        _seed_demo_and_commit(SeedTransactionSession(), config=None, fixture={})

    existing_file = storage_root.joinpath(*existing_path.split("/"))
    assert existing_file.read_bytes() == b"existing source"
    assert len(created_paths) == 19
    assert len(list(storage_root.rglob("*.md"))) == 1


def test_existing_policy_document_backfills_only_missing_chunks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    tenant_id = uuid4()
    filename = "SD-001-standard-account-terms.md"
    corpus_path = Path(__file__).resolve().parents[2] / "data" / "policies" / filename
    expected_chunks = chunk_policy_passages(
        parse_policy_document(filename, corpus_path.read_bytes()),
        FixedSeedEmbeddings().passage_token_count,
        max_tokens=EMBEDDING_MAX_TOKENS,
        overlap_tokens=48,
    )
    existing_chunk = expected_chunks[0]
    missing_embedding_chunk = expected_chunks[1]
    existing_document = SimpleNamespace(id=uuid4())
    missing_embedding_id = uuid4()
    access = SeedPolicyAccess(
        tenant_id,
        existing_document=existing_document,
        existing_chunks=[
            SimpleNamespace(
                id=uuid4(),
                section=existing_chunk.section,
                page=existing_chunk.page,
                text=existing_chunk.text,
                embedding=[1.0] + [0.0] * (EMBEDDING_DIMENSION - 1),
            ),
            SimpleNamespace(
                id=missing_embedding_id,
                section=missing_embedding_chunk.section,
                page=missing_embedding_chunk.page,
                text=missing_embedding_chunk.text,
                embedding=None,
            ),
        ],
    )
    created_paths: list[str] = []

    documents, created, existing = _seed_policy_documents(
        SeedTransactionSession(),
        access=access,
        owner_user=SimpleNamespace(id=uuid4()),
        embeddings=FixedSeedEmbeddings(),
        created_storage_paths=created_paths,
    )

    inserted_existing_chunks = [
        values
        for model, values in access.inserted
        if model is DocumentChunk and values["document_id"] == existing_document.id
    ]
    assert documents[filename].id == existing_document.id
    assert (created, existing) == (19, 1)
    assert len(inserted_existing_chunks) == len(expected_chunks) - 2
    assert len(access.updated) == 1
    assert access.updated[0][0] is DocumentChunk
    assert access.updated[0][1] == missing_embedding_id
    assert len(access.updated[0][2]["embedding"]) == EMBEDDING_DIMENSION
    assert len(created_paths) == 19
    assert all(
        len(values["embedding"]) == EMBEDDING_DIMENSION
        for _, values in access.inserted
        if "embedding" in values
    )


def test_successful_seed_commit_preserves_new_policy_files(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    storage_root = tmp_path / "documents"
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_root))
    tenant_id = uuid4()
    created_paths: list[str] = []

    def seed_policy_documents(
        session,
        *,
        config,
        fixture,
        created_policy_storage_paths,
    ):
        result = _insert_policy_corpus_for_test(
            session,
            tenant_id=tenant_id,
            created_storage_paths=created_policy_storage_paths,
        )
        created_paths.extend(created_policy_storage_paths)
        assert result[1:] == (20, 0)
        return SimpleNamespace()

    monkeypatch.setattr(seed_demo_module, "seed_demo_data", seed_policy_documents)
    session = SeedTransactionSession()

    _seed_demo_and_commit(session, config=None, fixture={})

    assert len(created_paths) == 20
    assert session.commits == 1
    assert session.rollbacks == 0
    assert len(list(storage_root.rglob("*.md"))) == 20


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
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    tenant_id = uuid4()
    env = _demo_env()
    config = resolve_demo_config(tenant_id=tenant_id, env=env)
    fixture = generate_synthetic_data(
        seed=DEFAULT_SEED,
        reference_date=DEFAULT_REFERENCE_DATE,
        tenant_id=tenant_id,
    )

    embeddings = FixedSeedEmbeddings()
    first = seed_demo_data(
        postgres_session,
        config=config,
        fixture=fixture,
        embeddings=embeddings,
    )

    assert first.tenant_id == tenant_id
    assert first.tenant_created is True
    assert first.users_created == 5
    assert first.users_existing == 0
    assert first.settings_seeded is True
    assert first.customers_created == 120
    assert first.invoices_created == 1500
    assert first.payments_created == len(fixture["payments"])
    assert first.promises_created == 30
    assert first.policy_documents_created == 20
    assert first.policy_documents_existing == 0
    assert first.policy_rules_created == 1
    assert first.policy_rules_existing == 0
    assert first.risk_scores_created == 120
    assert first.risk_scores_existing == 0
    assert first.customer_notes_created >= 15
    assert first.customer_notes_existing == 0
    assert first.recommendations_created == 4
    assert first.recommendations_existing == 0
    assert first.draft_versions_created == 4
    assert first.draft_versions_existing == 0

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
    owner_user_id = user_by_email["owner@example.synthetic"].id
    finance_manager_user_id = user_by_email["finance.manager@example.synthetic"].id
    assert owner_user_id != finance_manager_user_id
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
    assert len(payments) == len(fixture["payments"])
    assert len(promises) == 30
    assert {promise.source for promise in promises} == {"import"}
    assert all(
        promise.created_at.date() < promise.promise_date
        and promise.created_at.date() <= DEFAULT_REFERENCE_DATE
        for promise in promises
    )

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
    assert settings.settings["tone_defaults_by_tier"] == {
        "strategic": "formal",
        "regular": "friendly",
    }
    assert TenantSettingsSchema().tone_defaults_by_tier is None
    audit_actions = {
        entry.action
        for entry in postgres_session.scalars(
            select(AuditLog).where(AuditLog.tenant_id == tenant_id)
        ).all()
    }
    assert {"tenant_settings.seed", "demo.seed"}.issubset(audit_actions)

    risk_scores = list(
        postgres_session.scalars(
            select(RiskScore).where(RiskScore.tenant_id == tenant_id)
        ).all()
    )
    assert len(risk_scores) == 120
    assert {row.customer_id for row in risk_scores} == customer_ids
    for row in risk_scores[:5]:
        validated_risk = risk_score_response(row)
        assert 0 <= validated_risk.score <= 100
        assert len(validated_risk.factors) == 4
        assert all(factor.max_points is not None for factor in validated_risk.factors)

    notes = list(
        postgres_session.scalars(
            select(CustomerNote).where(CustomerNote.tenant_id == tenant_id)
        ).all()
    )
    assert len(notes) >= 15
    assert {note.source for note in notes} == {"ui"}
    assert {"collector", "call_outcome", "sales_rep"}.issubset(
        {note.note_type for note in notes}
    )
    strategic_ids = {c.id for c in customers if c.tier == "strategic"}
    assert any(
        note.note_type == "sales_rep" and note.customer_id in strategic_ids
        for note in notes
    )
    assert all(
        note.embedding is not None and len(note.embedding) == EMBEDDING_DIMENSION
        for note in notes
    )

    recommendations = list(
        postgres_session.scalars(
            select(Recommendation).where(Recommendation.tenant_id == tenant_id)
        ).all()
    )
    draft_versions = list(
        postgres_session.scalars(
            select(DraftVersion).where(DraftVersion.tenant_id == tenant_id)
        ).all()
    )
    agent_runs = {
        run.id: run
        for run in postgres_session.scalars(
            select(AgentRun).where(AgentRun.tenant_id == tenant_id)
        ).all()
    }
    assert len(recommendations) == 4
    assert len(draft_versions) == 4
    assert any(not rec.requires_manager_review for rec in recommendations)
    assert any(rec.requires_manager_review for rec in recommendations)
    assert any(
        rec.action == "TALK_TO_SALES_REP" and rec.customer_id in strategic_ids
        for rec in recommendations
    )
    for rec in recommendations:
        run = agent_runs[rec.agent_run_id]
        assert run.run_type == "recommendation"
        assert str(run.input.get("customer_id")) == str(rec.customer_id)
    assert all(
        draft.check_result.get("outcome") == "passed"
        and draft.check_result.get("unmatched_count") == 0
        for draft in draft_versions
    )

    documents = list(
        postgres_session.scalars(
            select(Document).where(Document.tenant_id == tenant_id)
        ).all()
    )
    chunks = list(
        postgres_session.scalars(
            select(DocumentChunk).where(DocumentChunk.tenant_id == tenant_id)
        ).all()
    )
    rules = list(
        postgres_session.scalars(
            select(PolicyRule).where(PolicyRule.tenant_id == tenant_id)
        ).all()
    )
    assert len(documents) == 20
    assert len(chunks) > 0
    document_ids = {document.id for document in documents}
    assert {chunk.document_id for chunk in chunks} == document_ids
    assert all(
        chunk.embedding is not None and len(chunk.embedding) == EMBEDDING_DIMENSION
        for chunk in chunks
    )
    assert len(rules) == 1
    assert all(
        document.uploaded_by in {user.id for user in users} for document in documents
    )
    assert all(document.uploaded_by == owner_user_id for document in documents)
    assert all(chunk.document_id in document_ids for chunk in chunks)
    assert all(rule.source_document_id in document_ids for rule in rules)
    assert all(rule.confirmed_by == finance_manager_user_id for rule in rules)
    assert all(rule.confirmed_by != owner_user_id for rule in rules)
    assert all(rule.active for rule in rules)
    assert all(
        any(
            _section_matches(chunk.section, rule.source_section)
            for chunk in postgres_session.scalars(
                select(DocumentChunk).where(
                    DocumentChunk.document_id == rule.source_document_id,
                )
            ).all()
        )
        for rule in rules
    )

    # Confirm repeat execution is non-destructive and preserves manual edits.
    sample_customer = customers[0]
    sample_customer.contact_person = "Preserved Local Edit"
    deleted_chunk = chunks[0]
    deleted_chunk_key = (deleted_chunk.section, deleted_chunk.page, deleted_chunk.text)
    original_chunk_ids = {chunk.id for chunk in chunks} - {deleted_chunk.id}
    postgres_session.delete(deleted_chunk)
    postgres_session.flush()
    manually_edited_rule = TenantConfigurationService(
        TenantScopedDataAccess(postgres_session, TenantContext(tenant_id))
    ).update_policy_rule(
        finance_manager_user_id,
        rules[0].id,
        PolicyRuleUpdate(
            name="Manually edited strategic coordination",
            outcome={"contact_assigned_sales_rep_first": False},
        ),
    )

    second = seed_demo_data(
        postgres_session,
        config=config,
        fixture=fixture,
        embeddings=embeddings,
    )

    assert second.tenant_created is False
    assert second.users_created == 0
    assert second.users_existing == 5
    assert second.settings_seeded is False
    assert second.customers_created == 0
    assert second.customers_existing == 120
    assert second.invoices_created == 0
    assert second.invoices_existing == 1500
    assert second.payments_created == 0
    assert second.payments_existing == len(fixture["payments"])
    assert second.promises_created == 0
    assert second.promises_existing == 30
    assert second.policy_documents_created == 0
    assert second.policy_documents_existing == 20
    assert second.policy_rules_created == 0
    assert second.policy_rules_existing == 1
    assert second.risk_scores_created == 0
    assert second.risk_scores_existing == 120
    assert second.customer_notes_created == 0
    assert second.customer_notes_existing == first.customer_notes_created
    assert second.recommendations_created == 0
    assert second.recommendations_existing == 4
    assert second.draft_versions_created == 0
    assert second.draft_versions_existing == 4

    repeated_rules = list(
        postgres_session.scalars(
            select(PolicyRule).where(PolicyRule.tenant_id == tenant_id)
        ).all()
    )
    assert len(repeated_rules) == 1
    assert repeated_rules[0].id == manually_edited_rule.id
    assert repeated_rules[0].name == "Manually edited strategic coordination"
    assert repeated_rules[0].outcome == {"contact_assigned_sales_rep_first": False}
    assert repeated_rules[0].active is False
    assert repeated_rules[0].confirmed_by is None

    refreshed_chunks = list(
        postgres_session.scalars(
            select(DocumentChunk).where(DocumentChunk.tenant_id == tenant_id)
        ).all()
    )
    assert len(refreshed_chunks) == len(chunks)
    assert original_chunk_ids.issubset({chunk.id for chunk in refreshed_chunks})
    assert deleted_chunk_key in {
        (chunk.section, chunk.page, chunk.text) for chunk in refreshed_chunks
    }
    assert {chunk.document_id for chunk in refreshed_chunks} == document_ids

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
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))
    other_tenant = Tenant(name="Other Unrelated Tenant", industry="Wholesale")
    postgres_session.add(other_tenant)
    postgres_session.flush()

    demo_tenant_id = uuid4()
    config = resolve_demo_config(tenant_id=demo_tenant_id, env=_demo_env())
    fixture = generate_synthetic_data(tenant_id=demo_tenant_id)
    seed_demo_data(
        postgres_session,
        config=config,
        fixture=fixture,
        embeddings=FixedSeedEmbeddings(),
    )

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
    assert (
        postgres_session.scalars(
            select(Document).where(Document.tenant_id == other_tenant.id)
        ).all()
        == []
    )
    assert (
        postgres_session.scalars(
            select(DocumentChunk).where(DocumentChunk.tenant_id == other_tenant.id)
        ).all()
        == []
    )
    assert (
        postgres_session.scalars(
            select(PolicyRule).where(PolicyRule.tenant_id == other_tenant.id)
        ).all()
        == []
    )
    assert (
        postgres_session.scalars(
            select(RiskScore).where(RiskScore.tenant_id == other_tenant.id)
        ).all()
        == []
    )
    assert (
        postgres_session.scalars(
            select(CustomerNote).where(CustomerNote.tenant_id == other_tenant.id)
        ).all()
        == []
    )
    assert (
        postgres_session.scalars(
            select(Recommendation).where(Recommendation.tenant_id == other_tenant.id)
        ).all()
        == []
    )
    assert (
        postgres_session.scalars(
            select(DraftVersion).where(DraftVersion.tenant_id == other_tenant.id)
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


class FailingSeedEmbeddings:
    def passage_token_count(self, text: str) -> int:
        return len(text.split())

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        raise EmbeddingError("Model cache not available offline.")


class InMemorySeedSession:
    """Minimal SQLAlchemy-like session stub for unit-testing seed helpers offline."""

    def __init__(self) -> None:
        self.added: list[object] = []
        self.flushes = 0

    def scalars(self, statement):
        entity = statement.column_descriptions[0]["entity"]
        col = statement.column_descriptions[0].get("expr")
        matches = [obj for obj in self.added if isinstance(obj, entity)]
        if hasattr(col, "key") and col is not entity:
            values = [getattr(obj, col.key) for obj in matches]
        else:
            values = matches
        return SimpleNamespace(all=lambda: list(values))

    def add(self, obj: object) -> None:
        self.added.append(obj)

    def add_all(self, objs) -> None:
        self.added.extend(objs)

    def flush(self) -> None:
        self.flushes += 1


def test_resolve_data_dir_supports_env_override_and_preserves_default(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("TAHSEEL_DATA_DIR", raising=False)
    assert resolve_data_dir() == Path(__file__).resolve().parents[2] / "data"

    custom_dir = tmp_path / "custom-data"
    monkeypatch.setenv("TAHSEEL_DATA_DIR", str(custom_dir))
    assert resolve_data_dir() == custom_dir

    # load_or_generate_fixture picks up TAHSEEL_DATA_DIR/demo/receivables.json
    import json

    fixture = generate_synthetic_data(
        seed=DEFAULT_SEED,
        reference_date=DEFAULT_REFERENCE_DATE,
        tenant_id=DEFAULT_TENANT_ID,
    )
    fixture["metadata"]["description"] = "Loaded via TAHSEEL_DATA_DIR override"
    demo_dir = custom_dir / "demo"
    demo_dir.mkdir(parents=True)
    (demo_dir / "receivables.json").write_text(json.dumps(fixture), encoding="utf-8")

    loaded = load_or_generate_fixture()
    assert loaded["metadata"]["description"] == "Loaded via TAHSEEL_DATA_DIR override"


def test_promise_created_at_is_historical_and_strictly_before_promise_date() -> None:
    ref_date = date(2026, 12, 15)
    inv_date = date(2026, 10, 1)

    with_timestamp = _promise_created_at(
        {
            "promise_date": "2026-12-18",
            "created_at": "2026-12-12T00:00:00+00:00",
        },
        invoice_date=inv_date,
        reference_date=ref_date,
    )
    assert with_timestamp.date() == date(2026, 12, 12)
    assert with_timestamp.date() < date(2026, 12, 18)
    assert with_timestamp.date() <= ref_date

    fallback = _promise_created_at(
        {"promise_date": "2026-11-20"},
        invoice_date=inv_date,
        reference_date=ref_date,
    )
    assert inv_date <= fallback.date() < date(2026, 11, 20)
    assert fallback.date() <= ref_date


def test_seed_customer_notes_degrades_gracefully_and_backfills_embeddings() -> None:
    from core.risk import RiskScoreResult

    tenant_id = uuid4()
    owner = SimpleNamespace(id=uuid4())
    manager = SimpleNamespace(id=uuid4())
    collector = SimpleNamespace(id=uuid4())
    ref_date = DEFAULT_REFERENCE_DATE

    customers = []
    invoices_by_customer = {}
    risk_by_customer = {}
    for idx in range(20):
        cid = uuid4()
        customers.append(
            SimpleNamespace(
                id=cid,
                name=f"Synthetic Distributor {idx + 1:03d}",
                tier="strategic" if idx % 5 == 0 else "regular",
                assigned_collector=collector.id,
                preferred_channel="whatsapp",
            )
        )
        invoices_by_customer[cid] = [
            SimpleNamespace(
                id=uuid4(),
                customer_id=cid,
                invoice_number=f"SYN-TEST-{idx + 1:04d}",
                invoice_date=date(2026, 10, 1),
                due_date=date(2026, 11, 1 + (idx % 20)),
                amount=Decimal("100000.00") + Decimal(idx * 5000),
                paid_amount=Decimal("0.00"),
                status="open",
            )
        ]
        risk_by_customer[cid] = RiskScoreResult(
            score=40 + idx, level="MEDIUM", factors=()
        )

    session = InMemorySeedSession()
    created, existing = _seed_customer_notes(
        session,
        tenant_id=tenant_id,
        customers=customers,
        invoices_by_customer=invoices_by_customer,
        risk_by_customer=risk_by_customer,
        owner_user=owner,
        finance_manager_user=manager,
        embeddings=FailingSeedEmbeddings(),
        reference_date=ref_date,
    )
    notes = [obj for obj in session.added if isinstance(obj, CustomerNote)]
    assert created == len(notes) >= 15
    assert existing == 0
    assert all(note.embedding is None for note in notes)
    assert all(note.source == "ui" for note in notes)
    assert {"collector", "call_outcome", "sales_rep"}.issubset(
        {note.note_type for note in notes}
    )
    assert any(any("\u0621" <= ch <= "\u064a" for ch in note.text) for note in notes)
    assert any(any("a" <= ch.lower() <= "z" for ch in note.text) for note in notes)

    # Re-run when embeddings become available: preserves notes and backfills embeddings.
    created_2, existing_2 = _seed_customer_notes(
        session,
        tenant_id=tenant_id,
        customers=customers,
        invoices_by_customer=invoices_by_customer,
        risk_by_customer=risk_by_customer,
        owner_user=owner,
        finance_manager_user=manager,
        embeddings=FixedSeedEmbeddings(),
        reference_date=ref_date,
    )
    assert created_2 == 0
    assert existing_2 == created
    assert all(
        note.embedding is not None and len(note.embedding) == EMBEDDING_DIMENSION
        for note in notes
    )


def test_seed_recommendations_and_drafts_pass_number_check_and_provenance() -> None:
    from core.risk import RiskScoreResult

    tenant_id = uuid4()
    owner = SimpleNamespace(id=uuid4())
    manager = SimpleNamespace(id=uuid4())
    collector_1 = SimpleNamespace(id=uuid4())
    collector_2 = SimpleNamespace(id=uuid4())
    ref_date = DEFAULT_REFERENCE_DATE

    fixture = generate_synthetic_data(
        seed=DEFAULT_SEED,
        reference_date=ref_date,
        tenant_id=tenant_id,
    )
    customers = [
        SimpleNamespace(
            id=uuid4(),
            name=c["name"],
            tier=c["tier"],
            assigned_collector=collector_1.id if i % 2 == 0 else collector_2.id,
            preferred_channel=c["preferred_channel"],
        )
        for i, c in enumerate(fixture["customers"])
    ]
    fixture_cust_to_obj = {
        c["id"]: customers[i] for i, c in enumerate(fixture["customers"])
    }
    invoices_by_customer: dict = {}
    for inv in fixture["invoices"]:
        cust = fixture_cust_to_obj[inv["customer_id"]]
        invoices_by_customer.setdefault(cust.id, []).append(
            SimpleNamespace(
                id=uuid4(),
                customer_id=cust.id,
                invoice_number=inv["invoice_number"],
                invoice_date=date.fromisoformat(inv["invoice_date"]),
                due_date=date.fromisoformat(inv["due_date"]),
                amount=Decimal(inv["amount"]),
                paid_amount=Decimal(inv["paid_amount"]),
                status=inv["status"],
            )
        )
    risk_by_customer = {
        c.id: RiskScoreResult(score=65, level="HIGH", factors=()) for c in customers
    }

    session = InMemorySeedSession()
    recs_c, recs_e, drafts_c, drafts_e = _seed_recommendations_and_drafts(
        session,
        tenant_id=tenant_id,
        customers=customers,
        invoices_by_customer=invoices_by_customer,
        risk_by_customer=risk_by_customer,
        owner_user=owner,
        finance_manager_user=manager,
        reference_date=ref_date,
    )
    assert (recs_c, recs_e, drafts_c, drafts_e) == (4, 0, 4, 0)

    runs = {obj.id: obj for obj in session.added if isinstance(obj, AgentRun)}
    recs = [obj for obj in session.added if isinstance(obj, Recommendation)]
    drafts = [obj for obj in session.added if isinstance(obj, DraftVersion)]

    assert len(recs) == 4
    assert len(drafts) == 4
    assert any(not rec.requires_manager_review for rec in recs)
    assert any(rec.requires_manager_review for rec in recs)
    assert any(rec.action == "TALK_TO_SALES_REP" for rec in recs)
    assert any(rec.action == "ESCALATE_TO_MANAGER" for rec in recs)
    for rec in recs:
        run = runs[rec.agent_run_id]
        assert run.run_type == "recommendation"
        assert str(run.input["customer_id"]) == str(rec.customer_id)
        assert run.status == "completed"
    for draft in drafts:
        assert draft.check_result["outcome"] == "passed"
        assert draft.check_result["unmatched_count"] == 0
        assert any("\u0621" <= ch <= "\u064a" for ch in draft.original_text)

    # Repeat call is idempotent.
    recs_c2, recs_e2, drafts_c2, drafts_e2 = _seed_recommendations_and_drafts(
        session,
        tenant_id=tenant_id,
        customers=customers,
        invoices_by_customer=invoices_by_customer,
        risk_by_customer=risk_by_customer,
        owner_user=owner,
        finance_manager_user=manager,
        reference_date=ref_date,
    )
    assert (recs_c2, recs_e2, drafts_c2, drafts_e2) == (0, 4, 0, 4)


def test_seed_defaults_description_has_no_stale_t021_comment() -> None:
    source = Path(seed_defaults_module.__file__).read_text(encoding="utf-8")
    assert "T-021" not in source
    assert "deferred" not in source.lower()
