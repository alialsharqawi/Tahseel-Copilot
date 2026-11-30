from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from api.v1.schemas import (
    CallResultCreateRequest,
    PromiseCreateRequest,
)
from services.customer_memory import (
    CustomerMemoryAmbiguityError,
    CustomerMemoryService,
    derive_promise_status,
)


def _payment(payment_date: date, amount: str) -> SimpleNamespace:
    return SimpleNamespace(
        payment_date=payment_date,
        amount=Decimal(amount),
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


def test_promise_broken_after_grace_deadline() -> None:
    status, resolved_at = derive_promise_status(
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 11, 30),
        payments=[_payment(date(2026, 12, 1), "50.00")],
        grace_days=2,
        reference_date=date(2026, 12, 3),
    )
    assert status == "broken"
    assert resolved_at is None


def test_multiple_promise_scenario_is_rejected_without_payment_allocation() -> None:
    customer_id = uuid4()
    invoice_id = uuid4()
    existing = SimpleNamespace(id=uuid4())
    invoice = SimpleNamespace(
        id=invoice_id,
        customer_id=customer_id,
        invoice_date=date(2026, 11, 1),
    )

    class FakeAccess:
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
        match="Multiple promises",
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
