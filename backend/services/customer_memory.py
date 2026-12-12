from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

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
from services.financial_loader import (
    derive_invoice_promises_as_of,
    derive_promise_status_as_of,
    to_calendar_date,
    utc_today,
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
    promise_created_date: date | None = None,
    invoice_date: date | None = None,
) -> tuple[PromiseStatus, datetime | None]:
    status, resolved_date = derive_promise_status_as_of(
        promised_amount=promised_amount,
        promise_date=promise_date,
        payments=payments,
        grace_days=grace_days,
        reference_date=reference_date,
        promise_created_date=promise_created_date,
        invoice_date=invoice_date,
    )
    resolved_at = (
        datetime.combine(resolved_date, datetime.min.time(), tzinfo=timezone.utc)
        if resolved_date is not None
        else None
    )
    return status, resolved_at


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

        grace_days = self._promise_grace_days()
        tz_name = self._tenant_timezone()
        status_date = (
            reference_date
            if reference_date is not None
            else (
                utc_today()
                if tz_name == "UTC"
                else datetime.now(ZoneInfo(tz_name)).date()
            )
        )
        payments = self.access.list(
            Payment,
            Payment.invoice_id == invoice_id,
            Payment.customer_id == customer_id,
        )
        existing = self.access.list(
            PromiseToPay,
            PromiseToPay.customer_id == customer_id,
            PromiseToPay.invoice_id == invoice_id,
        )
        existing_derived = derive_invoice_promises_as_of(
            promises=existing,
            payments=payments,
            grace_days=grace_days,
            reference_date=status_date,
            invoice_date=invoice.invoice_date,
            tz_name=tz_name,
        )
        for prior in existing:
            prior_status, prior_resolved_date = existing_derived[id(prior)]
            prior_resolved_at = (
                datetime.combine(
                    prior_resolved_date, datetime.min.time(), tzinfo=timezone.utc
                )
                if prior_resolved_date is not None
                else None
            )
            if prior_status == "pending":
                raise CustomerMemoryAmbiguityError(
                    "An active pending promise already exists for this invoice."
                )
            if prior.status == "pending":
                self.access.update(
                    PromiseToPay,
                    prior.id,
                    {
                        "status": prior_status,
                        "resolved_at": prior_resolved_at,
                    },
                )

        candidate_created_at = datetime.combine(
            status_date,
            datetime.max.time(),
            tzinfo=ZoneInfo(tz_name),
        )
        candidate = SimpleNamespace(
            promised_amount=promised_amount,
            promise_date=promise_date,
            created_at=candidate_created_at,
            id=None,
        )
        combined_derived = derive_invoice_promises_as_of(
            promises=[*existing, candidate],
            payments=payments,
            grace_days=grace_days,
            reference_date=status_date,
            invoice_date=invoice.invoice_date,
            tz_name=tz_name,
        )
        status, resolved_date = combined_derived[id(candidate)]
        resolved_at = (
            datetime.combine(resolved_date, datetime.min.time(), tzinfo=timezone.utc)
            if resolved_date is not None
            else None
        )

        record_values: dict[str, object] = {
            "customer_id": customer_id,
            "invoice_id": invoice_id,
            "promised_amount": promised_amount,
            "promise_date": promise_date,
            "status": status,
            "source": "ui",
            "recorded_by": actor_id,
            "resolved_at": resolved_at,
        }
        if reference_date is not None:
            record_values["created_at"] = datetime.combine(
                reference_date,
                datetime.min.time(),
                tzinfo=timezone.utc,
            )

        record = self.access.insert(PromiseToPay, record_values)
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
        tz_name = self._tenant_timezone()
        status_date = (
            reference_date
            if reference_date is not None
            else (
                utc_today()
                if tz_name == "UTC"
                else datetime.now(ZoneInfo(tz_name)).date()
            )
        )

        all_payments = self.access.list(
            Payment,
            Payment.customer_id == customer_id,
        )
        has_invoice_ids = all(
            hasattr(payment, "invoice_id") for payment in all_payments
        )
        payments_by_invoice: dict[UUID, list[Payment]] = {}
        eligible_fallback_payments: list[Payment] = []
        if has_invoice_ids:
            for payment in all_payments:
                if payment.payment_date <= status_date:
                    payments_by_invoice.setdefault(payment.invoice_id, []).append(
                        payment
                    )
        else:
            eligible_fallback_payments = [
                payment
                for payment in all_payments
                if payment.payment_date <= status_date
            ]

        invoice_date_cache: dict[UUID, date | None] = {}
        eligible_promises: list[PromiseToPay] = []
        promises_by_invoice: dict[UUID, list[PromiseToPay]] = {}
        for promise in promises:
            created_at = getattr(promise, "created_at", None)
            created_date = (
                to_calendar_date(created_at, tz_name)
                if created_at is not None
                else None
            )
            if created_date is not None and created_date > status_date:
                continue

            if promise.invoice_id not in invoice_date_cache:
                invoice = self.access.get(Invoice, promise.invoice_id)
                invoice_date_cache[promise.invoice_id] = (
                    invoice.invoice_date if invoice is not None else None
                )
            invoice_date = invoice_date_cache[promise.invoice_id]
            if invoice_date is not None and invoice_date > status_date:
                continue

            eligible_promises.append(promise)
            promises_by_invoice.setdefault(promise.invoice_id, []).append(promise)

        derived_by_promise_obj: dict[int, tuple[PromiseStatus, date | None]] = {}
        for inv_id, inv_promises in promises_by_invoice.items():
            payments = (
                payments_by_invoice.get(inv_id, [])
                if has_invoice_ids
                else eligible_fallback_payments
            )
            derived_by_promise_obj.update(
                derive_invoice_promises_as_of(
                    promises=inv_promises,
                    payments=payments,
                    grace_days=grace_days,
                    reference_date=status_date,
                    invoice_date=invoice_date_cache.get(inv_id),
                    tz_name=tz_name,
                )
            )

        views: list[PromiseStatusView] = []
        for promise in eligible_promises:
            status, resolved_date = derived_by_promise_obj[id(promise)]
            resolved_at = (
                datetime.combine(
                    resolved_date, datetime.min.time(), tzinfo=timezone.utc
                )
                if resolved_date is not None
                else None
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

    def _tenant_timezone(self) -> str:
        tenant_id = self.access.tenant_id
        settings = self.access.get(TenantSettings, tenant_id)
        if settings is None:
            return "UTC"
        raw = settings.settings.get("timezone", "UTC")
        if not isinstance(raw, str) or not raw.strip():
            return "UTC"
        try:
            ZoneInfo(raw.strip())
        except Exception:
            return "UTC"
        return raw.strip()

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
