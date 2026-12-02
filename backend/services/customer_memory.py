from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from db.models import (
    AuditLog,
    CustomerNote,
    Invoice,
    Payment,
    PromiseToPay,
    TenantSettings,
)
from db.tenant_access import TenantScopedDataAccess
from services.embeddings import (
    EmbeddingError,
    MultilingualEmbeddingService,
    get_embedding_service,
)


PromiseStatus = Literal["pending", "kept", "broken"]


@dataclass(frozen=True)
class PromiseStatusView:
    promise: PromiseToPay
    status: PromiseStatus
    resolved_at: datetime | None


class CustomerMemoryAmbiguityError(ValueError):
    pass


def derive_promise_status(
    *,
    promised_amount: Decimal,
    promise_date: date,
    payments: list[Payment],
    grace_days: int,
    reference_date: date,
) -> tuple[PromiseStatus, datetime | None]:
    deadline = promise_date + timedelta(days=grace_days)
    cumulative = Decimal("0.00")
    resolved_at: datetime | None = None

    ordered_payments = sorted(
        (payment for payment in payments if payment.payment_date <= deadline),
        key=lambda payment: payment.payment_date,
    )
    for payment in ordered_payments:
        cumulative += payment.amount
        if cumulative >= promised_amount:
            resolved_at = datetime.combine(
                payment.payment_date,
                datetime.min.time(),
                tzinfo=timezone.utc,
            )
            return "kept", resolved_at

    if reference_date <= deadline:
        return "pending", None
    return "broken", None


class CustomerMemoryService:
    def __init__(
        self,
        access: TenantScopedDataAccess,
        db: Session,
        embeddings: MultilingualEmbeddingService | None = None,
    ) -> None:
        self.access = access
        self.db = db
        self.embeddings = embeddings or get_embedding_service()

    def create_note(
        self,
        *,
        customer_id: UUID,
        actor_id: UUID,
        text: str,
        note_type: Literal["collector", "sales_rep", "call_outcome"],
    ) -> CustomerNote:
        normalized_text = text.strip()
        if not normalized_text:
            raise ValueError("Text must not be empty.")
        embeddings = self.embeddings.embed_passages([normalized_text])
        if len(embeddings) != 1:
            raise EmbeddingError("The embedding service returned an invalid batch.")
        embedding = embeddings[0]
        record = self.access.insert(
            CustomerNote,
            {
                "customer_id": customer_id,
                "note_type": note_type,
                "text": normalized_text,
                "embedding": embedding,
                "author_id": actor_id,
                "source": "ui",
            },
        )
        self._audit(
            actor_id,
            (
                "customer_memory.call_outcome.create"
                if note_type == "call_outcome"
                else "customer_memory.note.create"
            ),
            "call_outcome" if note_type == "call_outcome" else "customer_note",
            str(record.id),
            None,
            self._memory_snapshot(record),
        )
        return record

    def list_notes(self, customer_id: UUID) -> list[CustomerNote]:
        return self.access.list(
            CustomerNote,
            CustomerNote.customer_id == customer_id,
            CustomerNote.note_type != "call_outcome",
        )

    def create_promise(
        self,
        *,
        customer_id: UUID,
        invoice_id: UUID,
        promised_amount: Decimal,
        promise_date: date,
        actor_id: UUID,
        reference_date: date | None = None,
    ) -> PromiseToPay:
        invoice = self.access.get(Invoice, invoice_id)
        if invoice is None or invoice.customer_id != customer_id:
            raise ValueError("Invoice must belong to the selected customer.")
        if promise_date < invoice.invoice_date:
            raise ValueError("Promise date cannot precede the invoice date.")

        existing = self.access.list(
            PromiseToPay,
            PromiseToPay.customer_id == customer_id,
            PromiseToPay.invoice_id == invoice_id,
        )
        if existing:
            raise CustomerMemoryAmbiguityError(
                "Multiple promises against one invoice are not supported."
            )

        grace_days = self._promise_grace_days()
        payments = self.access.list(
            Payment,
            Payment.invoice_id == invoice_id,
            Payment.customer_id == customer_id,
        )
        status, resolved_at = derive_promise_status(
            promised_amount=promised_amount,
            promise_date=promise_date,
            payments=payments,
            grace_days=grace_days,
            reference_date=reference_date or datetime.now(timezone.utc).date(),
        )

        record = self.access.insert(
            PromiseToPay,
            {
                "customer_id": customer_id,
                "invoice_id": invoice_id,
                "promised_amount": promised_amount,
                "promise_date": promise_date,
                "status": status,
                "source": "ui",
                "recorded_by": actor_id,
                "resolved_at": resolved_at,
            },
        )
        self._audit(
            actor_id,
            "customer_memory.promise.create",
            "promise",
            str(record.id),
            None,
            self._memory_snapshot(record),
        )
        return record

    def list_promises(
        self,
        customer_id: UUID,
        *,
        reference_date: date | None = None,
    ) -> list[PromiseStatusView]:
        promises = self.access.list(
            PromiseToPay,
            PromiseToPay.customer_id == customer_id,
        )
        grace_days = self._promise_grace_days()
        status_date = reference_date or datetime.now(timezone.utc).date()

        invoice_ids = {promise.invoice_id for promise in promises}
        for invoice_id in invoice_ids:
            all_for_invoice = self.access.list(
                PromiseToPay,
                PromiseToPay.invoice_id == invoice_id,
            )
            if len(all_for_invoice) > 1:
                raise CustomerMemoryAmbiguityError(
                    "Multiple promises against one invoice are not supported."
                )

        views: list[PromiseStatusView] = []
        for promise in promises:
            payments = self.access.list(
                Payment,
                Payment.invoice_id == promise.invoice_id,
                Payment.customer_id == promise.customer_id,
            )
            status, resolved_at = derive_promise_status(
                promised_amount=promise.promised_amount,
                promise_date=promise.promise_date,
                payments=payments,
                grace_days=grace_days,
                reference_date=status_date,
            )
            views.append(
                PromiseStatusView(
                    promise=promise,
                    status=status,
                    resolved_at=resolved_at,
                )
            )
        return views

    def soft_delete(
        self,
        *,
        actor_id: UUID,
        model: type[CustomerNote] | type[PromiseToPay],
        record_id: UUID,
        entity_type: str,
    ) -> bool:
        record = self.access.get(model, record_id)
        if record is None:
            return False

        before = self._memory_snapshot(record)
        deleted = self.access.soft_delete(model, record_id)
        if not deleted:
            return False

        self._audit(
            actor_id,
            f"customer_memory.{entity_type}.delete",
            entity_type,
            str(record_id),
            before,
            self._memory_snapshot(record),
        )
        return True

    def _promise_grace_days(self) -> int:
        tenant_id = self.access.tenant_id
        settings = self.access.get(TenantSettings, tenant_id)
        if settings is None:
            return 2
        value = settings.settings.get("promise_grace_days", 2)
        return value if isinstance(value, int) and value >= 0 else 2

    def _audit(
        self,
        actor_id: UUID,
        action: str,
        entity_type: str,
        entity_id: str,
        before: dict[str, object] | None,
        after: dict[str, object] | None,
    ) -> None:
        self.access.insert(
            AuditLog,
            {
                "user_id": actor_id,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "before": before,
                "after": after,
            },
        )

    @staticmethod
    def _memory_snapshot(record: CustomerNote | PromiseToPay) -> dict[str, object]:
        if isinstance(record, CustomerNote):
            return {
                "id": str(record.id),
                "tenant_id": str(record.tenant_id),
                "customer_id": str(record.customer_id),
                "note_type": record.note_type,
                "text_length": len(record.text),
                "author_id": str(record.author_id),
                "source": record.source,
                "created_at": record.created_at.isoformat(),
                "deleted_at": (
                    record.deleted_at.isoformat()
                    if record.deleted_at is not None
                    else None
                ),
            }
        return {
            "id": str(record.id),
            "tenant_id": str(record.tenant_id),
            "customer_id": str(record.customer_id),
            "invoice_id": str(record.invoice_id),
            "promised_amount": format(record.promised_amount, "f"),
            "promise_date": record.promise_date.isoformat(),
            "status": record.status,
            "source": record.source,
            "recorded_by": str(record.recorded_by),
            "created_at": record.created_at.isoformat(),
            "resolved_at": (
                record.resolved_at.isoformat()
                if record.resolved_at is not None
                else None
            ),
            "deleted_at": (
                record.deleted_at.isoformat() if record.deleted_at is not None else None
            ),
        }
