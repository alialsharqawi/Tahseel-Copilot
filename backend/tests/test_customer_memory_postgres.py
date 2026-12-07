from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from db.models import (
    AuditLog,
    Customer,
    CustomerNote,
    Invoice,
    Payment,
    PromiseToPay,
    Tenant,
    TenantSettings,
    User,
)
from db.tenant_access import TenantContext, TenantScopedDataAccess
from services.customer_memory import (
    CustomerMemoryAmbiguityError,
    CustomerMemoryService,
    PromiseStatusView,
)
from services.memory_retrieval import recall_memory

BACKEND_DIR = Path(__file__).resolve().parents[1]


@pytest.fixture
def database_session(monkeypatch: pytest.MonkeyPatch):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run customer-memory PostgreSQL tests.")

    monkeypatch.setenv("DATABASE_URL", database_url)

    class SyntheticEmbeddings:
        def embed_passages(self, passages: list[str]) -> list[list[float]]:
            return [[1.0] + [0.0] * 383 for _ in passages]

    monkeypatch.setattr(
        "services.customer_memory.get_embedding_service",
        lambda: SyntheticEmbeddings(),
    )
    command.upgrade(Config(str(BACKEND_DIR / "alembic.ini")), "head")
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


def _seed_customer_memory(
    session: Session,
) -> tuple[Tenant, User, Customer, Invoice, TenantScopedDataAccess]:
    suffix = uuid4().hex
    tenant = Tenant(name=f"T045 test {suffix}", industry="distribution")
    session.add(tenant)
    session.flush()
    actor = User(
        tenant_id=tenant.id,
        name="T045 test owner",
        email=f"t045-{suffix}@example.test",
        password_hash="synthetic-test-hash",
        role="OWNER",
    )
    session.add(actor)
    session.flush()
    customer = Customer(
        tenant_id=tenant.id,
        name="T045 test customer",
        payment_terms="Net 30",
        tier="regular",
        status="active",
    )
    session.add(customer)
    session.flush()
    invoice = Invoice(
        tenant_id=tenant.id,
        customer_id=customer.id,
        invoice_number=f"T045-{suffix}",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
        amount=Decimal("1000.00"),
        paid_amount=Decimal("100.00"),
        status="open",
    )
    session.add(invoice)
    session.flush()
    access = TenantScopedDataAccess(session, TenantContext(tenant.id))
    return tenant, actor, customer, invoice, access


def test_persisted_payments_recalculate_promise_status_without_get_writes(
    database_session: Session,
) -> None:
    tenant, actor, customer, invoice, access = _seed_customer_memory(database_session)
    service = CustomerMemoryService(access, database_session)
    first_payment = Payment(
        tenant_id=tenant.id,
        customer_id=customer.id,
        invoice_id=invoice.id,
        amount=Decimal("40.00"),
        payment_date=date(2026, 12, 1),
        method="bank_transfer",
    )
    database_session.add(first_payment)
    database_session.flush()

    promise = service.create_promise(
        customer_id=customer.id,
        invoice_id=invoice.id,
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 30),
        actor_id=actor.id,
        reference_date=date(2026, 12, 3),
    )
    assert promise.status == "broken"
    assert promise.source == "ui"
    database_session.flush()

    second_payment = Payment(
        tenant_id=tenant.id,
        customer_id=customer.id,
        invoice_id=invoice.id,
        amount=Decimal("60.00"),
        payment_date=date(2026, 12, 2),
        method="bank_transfer",
    )
    database_session.add(second_payment)
    database_session.flush()

    status_date = date(2026, 12, 3)
    views = service.list_promises(customer.id, reference_date=status_date)
    assert len(views) == 1
    assert isinstance(views[0], PromiseStatusView)
    assert views[0].status == "kept"
    assert views[0].resolved_at == datetime(2026, 12, 2, tzinfo=timezone.utc)
    assert promise.status == "broken"
    assert promise.resolved_at == datetime(2026, 12, 2, tzinfo=timezone.utc)

    second_payment.amount = Decimal("50.00")
    database_session.flush()
    assert (
        service.list_promises(customer.id, reference_date=status_date)[0].status
        == "broken"
    )

    second_payment.amount = Decimal("60.00")
    second_payment.payment_date = date(2026, 12, 3)
    database_session.flush()
    assert (
        service.list_promises(customer.id, reference_date=status_date)[0].status
        == "broken"
    )

    late_only = Payment(
        tenant_id=tenant.id,
        customer_id=customer.id,
        invoice_id=invoice.id,
        amount=Decimal("100.00"),
        payment_date=date(2026, 12, 4),
        method="bank_transfer",
    )
    database_session.add(late_only)
    database_session.flush()
    assert (
        service.list_promises(customer.id, reference_date=status_date)[0].status
        == "broken"
    )

    second_payment.payment_date = date(2026, 12, 2)
    database_session.flush()
    refreshed = service.list_promises(
        customer.id,
        reference_date=status_date,
    )[0]
    assert refreshed.status == "kept"
    assert refreshed.resolved_at == datetime(2026, 12, 2, tzinfo=timezone.utc)
    stored = database_session.get(PromiseToPay, promise.id)
    assert stored is promise
    assert stored.status == "broken"
    assert stored.resolved_at == datetime(2026, 12, 2, tzinfo=timezone.utc)


def test_tenant_specific_promise_grace_period_is_used(
    database_session: Session,
) -> None:
    tenant, actor, customer, invoice, access = _seed_customer_memory(database_session)
    database_session.add(
        TenantSettings(
            tenant_id=tenant.id,
            settings={"promise_grace_days": 4},
            updated_by=actor.id,
        )
    )
    database_session.add(
        Payment(
            tenant_id=tenant.id,
            customer_id=customer.id,
            invoice_id=invoice.id,
            amount=Decimal("100.00"),
            payment_date=date(2026, 12, 4),
            method="bank_transfer",
        )
    )
    database_session.flush()

    promise = CustomerMemoryService(access, database_session).create_promise(
        customer_id=customer.id,
        invoice_id=invoice.id,
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 30),
        actor_id=actor.id,
        reference_date=date(2026, 12, 5),
    )
    assert promise.status == "kept"
    assert promise.resolved_at == datetime(2026, 12, 4, tzinfo=timezone.utc)


def test_memory_mutations_and_audits_share_one_transaction(
    database_session: Session,
) -> None:
    tenant, actor, customer, invoice, access = _seed_customer_memory(database_session)
    service = CustomerMemoryService(access, database_session)
    note = service.create_note(
        customer_id=customer.id,
        actor_id=actor.id,
        text="Sensitive customer note",
        note_type="collector",
    )
    call_result = service.create_note(
        customer_id=customer.id,
        actor_id=actor.id,
        text="Call result text",
        note_type="call_outcome",
    )
    assert note.embedding == [1.0] + [0.0] * 383
    assert call_result.embedding == [1.0] + [0.0] * 383
    promise = service.create_promise(
        customer_id=customer.id,
        invoice_id=invoice.id,
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 12, 1),
        actor_id=actor.id,
        reference_date=date(2026, 12, 1),
    )
    payment = Payment(
        tenant_id=tenant.id,
        customer_id=customer.id,
        invoice_id=invoice.id,
        amount=Decimal("100.00"),
        payment_date=date(2026, 12, 2),
        method="bank_transfer",
    )
    database_session.add(payment)
    database_session.flush()

    creation_audits = list(
        database_session.scalars(
            select(AuditLog).where(AuditLog.tenant_id == tenant.id)
        ).all()
    )
    assert {entry.action for entry in creation_audits} == {
        "customer_memory.note.create",
        "customer_memory.call_outcome.create",
        "customer_memory.promise.create",
    }
    note_audit = next(
        entry for entry in creation_audits if entry.entity_id == str(note.id)
    )
    assert note_audit.after["tenant_id"] == str(tenant.id)
    assert note_audit.after["created_at"]
    assert note_audit.after["deleted_at"] is None
    assert "text" not in note_audit.after
    promise_audit = next(
        entry for entry in creation_audits if entry.entity_id == str(promise.id)
    )
    assert promise_audit.after["invoice_id"] == str(invoice.id)
    assert promise_audit.after["status"] == "pending"
    assert promise_audit.after["source"] == "ui"
    assert promise_audit.after["resolved_at"] is None

    assert service.soft_delete(
        actor_id=actor.id,
        model=CustomerNote,
        record_id=note.id,
        entity_type="note",
    )
    assert service.soft_delete(
        actor_id=actor.id,
        model=CustomerNote,
        record_id=call_result.id,
        entity_type="call_outcome",
    )
    assert service.soft_delete(
        actor_id=actor.id,
        model=PromiseToPay,
        record_id=promise.id,
        entity_type="promise",
    )
    database_session.flush()

    delete_audits = {
        entry.entity_id: entry
        for entry in database_session.scalars(
            select(AuditLog).where(
                AuditLog.tenant_id == tenant.id,
                AuditLog.action.like("customer_memory.%.delete"),
            )
        ).all()
    }
    promise_delete = delete_audits[str(promise.id)]
    assert promise_delete.before["created_at"]
    assert promise_delete.before["resolved_at"] is None
    assert promise_delete.before["status"] == "pending"
    assert promise_delete.before["invoice_id"] == str(invoice.id)
    assert promise_delete.before["deleted_at"] is None
    assert promise_delete.after["deleted_at"]

    assert database_session.get(PromiseToPay, promise.id) is promise
    assert promise.deleted_at is not None
    assert access.list(PromiseToPay, PromiseToPay.id == promise.id) == []
    stored_invoice = database_session.get(Invoice, invoice.id)
    stored_payment = database_session.get(Payment, payment.id)
    assert stored_invoice is invoice
    assert stored_invoice.amount == Decimal("1000.00")
    assert stored_invoice.paid_amount == Decimal("100.00")
    assert stored_payment is payment
    assert stored_payment.invoice_id == invoice.id
    assert stored_payment.amount == Decimal("100.00")


def test_audit_insert_failure_rolls_back_memory_record(
    database_session: Session,
) -> None:
    tenant, actor, customer, _invoice, access = _seed_customer_memory(database_session)
    service = CustomerMemoryService(access, database_session)

    def fail_audit_flush(session: Session, _flush_context, _instances) -> None:
        if any(isinstance(record, AuditLog) for record in session.new):
            raise SQLAlchemyError("synthetic audit insertion failure")

    event.listen(database_session, "before_flush", fail_audit_flush)
    try:
        with pytest.raises(SQLAlchemyError, match="audit insertion failure"):
            service.create_note(
                customer_id=customer.id,
                actor_id=actor.id,
                text="Must roll back",
                note_type="collector",
            )
    finally:
        event.remove(database_session, "before_flush", fail_audit_flush)
        database_session.rollback()

    assert access.list(CustomerNote) == []
    assert (
        database_session.scalars(
            select(AuditLog).where(AuditLog.tenant_id == tenant.id)
        ).all()
        == []
    )


def test_commit_failure_rolls_back_memory_and_audit_records(
    database_session: Session,
) -> None:
    tenant, actor, customer, _invoice, access = _seed_customer_memory(database_session)
    service = CustomerMemoryService(access, database_session)
    note = service.create_note(
        customer_id=customer.id,
        actor_id=actor.id,
        text="Must roll back at commit",
        note_type="collector",
    )

    def fail_commit(_session: Session) -> None:
        raise SQLAlchemyError("synthetic commit failure")

    event.listen(database_session, "before_commit", fail_commit)
    try:
        with pytest.raises(SQLAlchemyError, match="commit failure"):
            database_session.commit()
    finally:
        event.remove(database_session, "before_commit", fail_commit)
        database_session.rollback()

    assert database_session.get(CustomerNote, note.id) is None
    assert (
        database_session.scalar(
            select(AuditLog).where(
                AuditLog.tenant_id == tenant.id,
                AuditLog.entity_id == str(note.id),
            )
        )
        is None
    )


def test_memory_recall_is_scoped_to_tenant_and_customer(
    database_session: Session,
) -> None:
    tenant_a, actor_a, customer_a, _invoice_a, access_a = _seed_customer_memory(
        database_session
    )
    tenant_b, actor_b, customer_b, _invoice_b, access_b = _seed_customer_memory(
        database_session
    )
    customer_a2 = Customer(
        tenant_id=tenant_a.id,
        name="T046 second customer",
        payment_terms="Net 30",
        tier="regular",
        status="active",
    )
    database_session.add(customer_a2)
    database_session.flush()
    service_a = CustomerMemoryService(access_a, database_session)
    service_b = CustomerMemoryService(access_b, database_session)
    note_a = service_a.create_note(
        customer_id=customer_a.id,
        actor_id=actor_a.id,
        text="اتفقنا على تحويل الدفعة يوم الجمعة.",
        note_type="collector",
    )
    note_a2 = service_a.create_note(
        customer_id=customer_a2.id,
        actor_id=actor_a.id,
        text="Agreed to pay on Friday.",
        note_type="collector",
    )
    service_b.create_note(
        customer_id=customer_b.id,
        actor_id=actor_b.id,
        text="Agreed to pay on Friday.",
        note_type="collector",
    )

    class QueryEmbedding:
        def embed_query(self, _query: str) -> list[float]:
            return [1.0] + [0.0] * 383

    result = recall_memory(
        "When is the agreed payment? موعد الدفع",
        customer_a.id,
        access_a,
        QueryEmbedding(),  # type: ignore[arg-type]
    )

    assert [memory.id for memory in result.memories] == [note_a.id]
    assert result.memories[0].customer_id == customer_a.id
    assert note_a2.id not in {memory.id for memory in result.memories}
    assert tenant_a.id != tenant_b.id


def test_recent_legacy_note_without_embedding_is_context_not_evidence(
    database_session: Session,
) -> None:
    tenant, actor, customer, _invoice, access = _seed_customer_memory(database_session)
    legacy_note = CustomerNote(
        tenant_id=tenant.id,
        customer_id=customer.id,
        note_type="collector",
        text="Legacy note without a stored vector.",
        embedding=None,
        author_id=actor.id,
        source="ui",
    )
    database_session.add(legacy_note)
    database_session.flush()

    class QueryEmbedding:
        def embed_query(self, _query: str) -> list[float]:
            return [1.0] + [0.0] * 383

    result = recall_memory(
        "What was agreed?",
        customer.id,
        access,
        QueryEmbedding(),  # type: ignore[arg-type]
    )

    assert [memory.id for memory in result.memories] == [legacy_note.id]
    assert result.memories[0].relevance == 0
    assert result.no_relevant_memory_found is True


def test_older_legacy_note_without_embedding_is_not_semantically_retrieved(
    database_session: Session,
) -> None:
    tenant, actor, customer, _invoice, access = _seed_customer_memory(database_session)
    older_note = CustomerNote(
        tenant_id=tenant.id,
        customer_id=customer.id,
        note_type="collector",
        text="Old note without an embedding.",
        embedding=None,
        author_id=actor.id,
        source="ui",
        created_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
    )
    database_session.add(older_note)
    database_session.flush()
    service = CustomerMemoryService(access, database_session)
    recent_notes = [
        service.create_note(
            customer_id=customer.id,
            actor_id=actor.id,
            text=f"Synthetic current note {index}.",
            note_type="collector",
        )
        for index in range(3)
    ]

    class QueryEmbedding:
        def embed_query(self, _query: str) -> list[float]:
            return [1.0] + [0.0] * 383

    result = recall_memory(
        "What was agreed?",
        customer.id,
        access,
        QueryEmbedding(),  # type: ignore[arg-type]
    )

    returned_ids = {memory.id for memory in result.memories}
    assert returned_ids == {note.id for note in recent_notes}
    assert older_note.id not in returned_ids


def test_concurrent_promise_creation_is_rejected_by_database_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip(
            "Set TEST_DATABASE_URL to run concurrent promise integration tests."
        )

    monkeypatch.setenv("DATABASE_URL", database_url)
    command.upgrade(Config(str(BACKEND_DIR / "alembic.ini")), "head")
    engine = create_engine(database_url)
    tenant_id: UUID | None = None
    try:
        with Session(engine) as session:
            tenant, actor, customer, invoice, _access = _seed_customer_memory(session)
            tenant_id = tenant.id
            session.commit()
            actor_id, customer_id, invoice_id = actor.id, customer.id, invoice.id

        promise_insert = Barrier(2)

        def create_concurrently() -> str:
            with Session(engine) as session:
                access = TenantScopedDataAccess(
                    session,
                    TenantContext(tenant_id),
                )
                service = CustomerMemoryService(access, session)

                def wait_before_promise_insert(
                    flushing_session: Session,
                    _flush_context,
                    _instances,
                ) -> None:
                    if any(
                        isinstance(record, PromiseToPay)
                        for record in flushing_session.new
                    ):
                        promise_insert.wait(timeout=10)

                event.listen(session, "before_flush", wait_before_promise_insert)
                try:
                    service.create_promise(
                        customer_id=customer_id,
                        invoice_id=invoice_id,
                        promised_amount=Decimal("100.00"),
                        promise_date=date(2026, 12, 1),
                        actor_id=actor_id,
                        reference_date=date(2026, 12, 1),
                    )
                    session.commit()
                    return "created"
                except CustomerMemoryAmbiguityError:
                    session.rollback()
                    return "duplicate"
                except IntegrityError:
                    session.rollback()
                    return "constraint"
                finally:
                    event.remove(session, "before_flush", wait_before_promise_insert)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _index: create_concurrently(), range(2)))
        assert results.count("created") == 1
        assert results.count("constraint") == 1
    finally:
        if tenant_id is not None:
            with Session(engine) as session:
                session.execute(
                    AuditLog.__table__.delete().where(AuditLog.tenant_id == tenant_id)
                )
                session.execute(
                    PromiseToPay.__table__.delete().where(
                        PromiseToPay.tenant_id == tenant_id
                    )
                )
                session.execute(
                    Payment.__table__.delete().where(Payment.tenant_id == tenant_id)
                )
                session.execute(
                    Invoice.__table__.delete().where(Invoice.tenant_id == tenant_id)
                )
                session.execute(
                    CustomerNote.__table__.delete().where(
                        CustomerNote.tenant_id == tenant_id
                    )
                )
                session.execute(
                    Customer.__table__.delete().where(Customer.tenant_id == tenant_id)
                )
                session.execute(
                    TenantSettings.__table__.delete().where(
                        TenantSettings.tenant_id == tenant_id
                    )
                )
                session.execute(
                    User.__table__.delete().where(User.tenant_id == tenant_id)
                )
                session.execute(Tenant.__table__.delete().where(Tenant.id == tenant_id))
                session.commit()
        engine.dispose()
