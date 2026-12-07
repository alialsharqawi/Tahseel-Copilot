from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from api.v1.schemas import (
    CallResultCreateRequest,
    CustomerNoteCreateRequest,
    PromiseCreateRequest,
    RetrievedMemoryResponse,
)
from db.models import CustomerNote, PromiseToPay, TenantSettings
from services.customer_memory import (
    CustomerMemoryAmbiguityError,
    CustomerMemoryService,
    derive_promise_status,
)
from services.embeddings import EmbeddingError


def _payment(payment_date: date, amount: str) -> SimpleNamespace:
    return SimpleNamespace(
        payment_date=payment_date,
        amount=Decimal(amount),
    )


def test_note_is_embedded_before_it_is_saved_and_audited() -> None:
    tenant_id = uuid4()
    customer_id = uuid4()
    author_id = uuid4()
    vector = [1.0] + [0.0] * 383
    calls: list[list[str]] = []
    inserted: list[dict[str, object]] = []

    class FakeEmbeddings:
        def embed_passages(self, passages: list[str]) -> list[list[float]]:
            calls.append(passages)
            return [vector]

    class FakeAccess:
        def __init__(self) -> None:
            self.tenant_id = tenant_id

        def insert(self, model, values):
            if model is CustomerNote:
                inserted.append(dict(values))
                return CustomerNote(
                    id=uuid4(),
                    tenant_id=tenant_id,
                    customer_id=customer_id,
                    note_type=values["note_type"],
                    text=values["text"],
                    embedding=values["embedding"],
                    author_id=author_id,
                    source="ui",
                    created_at=datetime.now(timezone.utc),
                )
            return SimpleNamespace()

    service = CustomerMemoryService(FakeAccess(), object(), FakeEmbeddings())  # type: ignore[arg-type]
    service.create_note(
        customer_id=customer_id,
        actor_id=author_id,
        text="Agreed to pay on Friday.",
        note_type="collector",
    )

    assert calls == [["Agreed to pay on Friday."]]
    assert inserted[0]["embedding"] == vector


def test_note_is_not_saved_when_embedding_generation_fails() -> None:
    class FailingEmbeddings:
        def embed_passages(self, _passages: list[str]) -> list[list[float]]:
            raise EmbeddingError("synthetic embedding failure")

    class FakeAccess:
        tenant_id = uuid4()

        def insert(self, *_args, **_kwargs):
            raise AssertionError("memory must not be inserted without an embedding")

    with pytest.raises(EmbeddingError, match="synthetic embedding failure"):
        CustomerMemoryService(
            FakeAccess(),
            object(),
            FailingEmbeddings(),  # type: ignore[arg-type]
        ).create_note(
            customer_id=uuid4(),
            actor_id=uuid4(),
            text="Agreed to pay on Friday.",
            note_type="collector",
        )


def test_note_is_not_saved_when_embedding_batch_is_malformed() -> None:
    class MalformedEmbeddings:
        def embed_passages(self, _passages: list[str]) -> list[list[float]]:
            return []

    class FakeAccess:
        tenant_id = uuid4()

        def insert(self, *_args, **_kwargs):
            raise AssertionError("memory must not be inserted without an embedding")

    with pytest.raises(EmbeddingError, match="invalid batch"):
        CustomerMemoryService(
            FakeAccess(),
            object(),
            MalformedEmbeddings(),  # type: ignore[arg-type]
        ).create_note(
            customer_id=uuid4(),
            actor_id=uuid4(),
            text="A synthetic note",
            note_type="collector",
        )


def test_customer_note_text_is_trimmed_and_empty_text_is_rejected() -> None:
    with pytest.raises(ValidationError):
        CustomerNoteCreateRequest.model_validate({"text": "   "})

    request = CustomerNoteCreateRequest.model_validate({"text": "  agreed  "})
    assert request.text == "agreed"


def test_retrieved_memory_rejects_non_customer_note_citation() -> None:
    note_id = uuid4()
    with pytest.raises(ValidationError):
        RetrievedMemoryResponse.model_validate(
            {
                "id": note_id,
                "customer_id": uuid4(),
                "text": "Synthetic note",
                "note_type": "collector",
                "author_id": uuid4(),
                "source": "ui",
                "created_at": datetime.now(timezone.utc),
                "relevance": 0.9,
                "is_recent": True,
                "citation": {"type": "document_chunk", "note_id": note_id},
            }
        )


def test_promise_pending_before_grace_deadline() -> None:
    status, resolved_at = derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 30),
        payments=[_payment(date(2026, 11, 29), "50.00")],
        grace_days=2,
        reference_date=date(2026, 12, 1),
    )
    assert status == "pending"
    assert resolved_at is None


def test_single_payment_keeps_promise_and_sets_resolution_date() -> None:
    status, resolved_at = derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 30),
        payments=[_payment(date(2026, 12, 1), "100.00")],
        grace_days=2,
        reference_date=date(2026, 12, 3),
    )
    assert status == "kept"
    assert resolved_at == datetime(2026, 12, 1, tzinfo=timezone.utc)


def test_promise_kept_on_exact_grace_deadline() -> None:
    status, resolved_at = derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 30),
        payments=[
            _payment(date(2026, 12, 1), "40.00"),
            _payment(date(2026, 12, 2), "60.00"),
        ],
        grace_days=2,
        reference_date=date(2026, 12, 2),
    )
    assert status == "kept"
    assert resolved_at == datetime(2026, 12, 2, tzinfo=timezone.utc)


def test_payment_changes_and_late_payments_recalculate_status() -> None:
    promise_date = date(2026, 11, 30)
    reference_date = date(2026, 12, 3)
    original_payment = _payment(date(2026, 12, 1), "40.00")

    assert derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=promise_date,
        payments=[original_payment],
        grace_days=2,
        reference_date=reference_date,
    ) == ("broken", datetime(2026, 12, 2, tzinfo=timezone.utc))

    changed_amount = _payment(date(2026, 12, 1), "100.00")
    assert derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=promise_date,
        payments=[changed_amount],
        grace_days=2,
        reference_date=reference_date,
    ) == ("kept", datetime(2026, 12, 1, tzinfo=timezone.utc))

    changed_date = _payment(date(2026, 12, 3), "100.00")
    assert derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=promise_date,
        payments=[changed_date],
        grace_days=2,
        reference_date=reference_date,
    ) == ("broken", datetime(2026, 12, 2, tzinfo=timezone.utc))

    late_payment_added = _payment(date(2026, 12, 3), "100.00")
    assert derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=promise_date,
        payments=[original_payment, late_payment_added],
        grace_days=2,
        reference_date=reference_date,
    ) == ("broken", datetime(2026, 12, 2, tzinfo=timezone.utc))


def test_custom_grace_period_is_inclusive() -> None:
    status, resolved_at = derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 30),
        payments=[_payment(date(2026, 12, 4), "100.00")],
        grace_days=4,
        reference_date=date(2026, 12, 5),
    )
    assert status == "kept"
    assert resolved_at == datetime(2026, 12, 4, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("grace_days", "payment_day"),
    [(None, date(2026, 12, 2)), (4, date(2026, 12, 4))],
)
def test_promise_list_derives_status_without_mutating_persisted_record(
    grace_days: int | None,
    payment_day: date,
) -> None:
    customer_id = uuid4()
    invoice_id = uuid4()
    promise = SimpleNamespace(
        id=uuid4(),
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 30),
        status="pending",
        resolved_at=None,
    )
    payment = _payment(payment_day, "100.00")

    class FakeAccess:
        tenant_id = uuid4()

        def get(self, model: type[object], _record_id: UUID) -> object | None:
            if model is TenantSettings and grace_days is not None:
                return SimpleNamespace(settings={"promise_grace_days": grace_days})
            return None

        def list(self, model: type[object], *conditions: object) -> list[object]:
            if model is PromiseToPay:
                return [promise]
            return [payment]

    views = CustomerMemoryService(FakeAccess(), object()).list_promises(  # type: ignore[arg-type]
        customer_id,
        reference_date=date(2026, 12, 5),
    )
    assert len(views) == 1
    assert views[0].status == "kept"
    assert views[0].resolved_at == datetime.combine(
        payment_day,
        datetime.min.time(),
        tzinfo=timezone.utc,
    )
    assert promise.status == "pending"
    assert promise.resolved_at is None


def test_promise_broken_after_grace_deadline() -> None:
    status, resolved_at = derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 30),
        payments=[_payment(date(2026, 12, 1), "50.00")],
        grace_days=2,
        reference_date=date(2026, 12, 3),
    )
    assert status == "broken"
    assert resolved_at == datetime(2026, 12, 2, tzinfo=timezone.utc)


def test_multiple_promise_scenario_is_rejected_without_payment_allocation() -> None:
    customer_id = uuid4()
    invoice_id = uuid4()
    existing = SimpleNamespace(
        id=uuid4(),
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 12, 1),
        status="pending",
        created_at=datetime(2026, 11, 28, tzinfo=timezone.utc),
    )
    invoice = SimpleNamespace(
        id=invoice_id,
        customer_id=customer_id,
        invoice_date=date(2026, 11, 1),
    )

    class FakeAccess:
        tenant_id = uuid4()

        def get(self, model: type[object], record_id: UUID) -> object | None:
            if getattr(model, "__name__", "") == "Invoice":
                return invoice
            return None

        def list(self, model: type[object], *conditions: object) -> list[object]:
            if getattr(model, "__name__", "") == "PromiseToPay":
                return [existing]
            return []

    service = CustomerMemoryService(FakeAccess(), object())  # type: ignore[arg-type]
    with pytest.raises(
        CustomerMemoryAmbiguityError,
        match="active pending promise",
    ):
        service.create_promise(
            customer_id=customer_id,
            invoice_id=invoice_id,
            promised_amount=Decimal("100.00"),
            promise_date=date(2026, 12, 1),
            actor_id=uuid4(),
            reference_date=date(2026, 12, 1),
        )


def test_client_cannot_supply_memory_status_or_author_fields() -> None:
    with pytest.raises(ValidationError):
        PromiseCreateRequest.model_validate(
            {
                "invoice_id": str(uuid4()),
                "promised_amount": "100.00",
                "promise_date": "2026-12-01",
                "status": "kept",
                "recorded_by": str(uuid4()),
                "tenant_id": str(uuid4()),
            }
        )


def test_call_result_schema_has_no_approved_outcome_enum() -> None:
    request = CallResultCreateRequest.model_validate(
        {"text": "Customer answered and requested a callback."}
    )
    assert request.text


@pytest.mark.parametrize(
    "amount",
    [
        "0",
        "-0.01",
        "-100",
        "1000000000000.00",
        "1.001",
        "9999999999999.99",
        "NaN",
        "Infinity",
        "-Infinity",
    ],
)
def test_promise_amount_rejects_database_incompatible_values(amount: str) -> None:
    with pytest.raises(ValidationError):
        PromiseCreateRequest.model_validate(
            {
                "invoice_id": str(uuid4()),
                "promised_amount": amount,
                "promise_date": "2026-12-01",
            }
        )


@pytest.mark.parametrize(
    "amount",
    [
        "0.01",
        "999999999999.99",
        "100.20",
    ],
)
def test_promise_amount_accepts_numeric_boundary_values(amount: str) -> None:
    request = PromiseCreateRequest.model_validate(
        {
            "invoice_id": str(uuid4()),
            "promised_amount": amount,
            "promise_date": "2026-12-01",
        }
    )
    assert request.promised_amount == Decimal(amount).quantize(Decimal("0.01"))
