from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal, Protocol, cast
from uuid import UUID

from configuration.schemas import TenantSettingsSchema
from core.forecast import PromiseInput as ForecastPromiseInput
from core.receivables import InvoiceInput, PaymentInput
from core.risk import PromiseInput as RiskPromiseInput
from db.models import Invoice, Payment, PromiseToPay, TenantSettings, User
from db.tenant_access import TenantScopedDataAccess


class RiskConfigurationNotFound(LookupError):
    """Raised when validated settings are unavailable for the authenticated tenant."""


ZERO = Decimal("0")
InvoiceStatus = Literal["open", "paid", "disputed"]
PromiseStatus = Literal["pending", "kept", "broken"]
IntegrityReason = Literal[
    "payment_missing_invoice",
    "payment_customer_mismatch",
    "promise_missing_invoice",
    "promise_customer_mismatch",
]


class PaymentLike(Protocol):
    payment_date: date
    amount: Decimal


class FinancialDataIntegrityError(ValueError):
    """Raised when tenant-scoped financial relationships are inconsistent."""

    def __init__(self, reason: IntegrityReason, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class DerivedPromiseRecord:
    promise: PromiseToPay
    invoice: Invoice
    status: PromiseStatus
    resolved_date: date | None

    @property
    def resolved_at(self) -> datetime | None:
        if self.resolved_date is None:
            return None
        return datetime.combine(
            self.resolved_date,
            datetime.min.time(),
            tzinfo=timezone.utc,
        )


@dataclass(frozen=True)
class LoadedFinancialData:
    report_date: date
    grace_days: int
    all_invoices: tuple[Invoice, ...]
    eligible_invoices: tuple[Invoice, ...]
    invoice_by_id: dict[UUID, Invoice]
    invoice_inputs: tuple[InvoiceInput, ...]
    eligible_payments: tuple[Payment, ...]
    payment_inputs: tuple[PaymentInput, ...]
    payments_by_invoice: dict[UUID, tuple[Payment, ...]]
    eligible_promises: tuple[PromiseToPay, ...]
    derived_promises: tuple[DerivedPromiseRecord, ...]
    forecast_promise_inputs: tuple[ForecastPromiseInput, ...]
    risk_promise_inputs_by_customer: dict[UUID, tuple[RiskPromiseInput, ...]]
    invoices_by_customer: dict[UUID, tuple[Invoice, ...]]
    payments_by_customer: dict[UUID, tuple[Payment, ...]]
    promises_by_customer: dict[UUID, tuple[PromiseToPay, ...]]
    derived_promises_by_customer: dict[UUID, tuple[DerivedPromiseRecord, ...]]


def utc_today() -> date:
    """Return the canonical UTC calendar date used as endpoint default clock."""
    return datetime.now(timezone.utc).date()


def load_tenant_settings(
    access: TenantScopedDataAccess,
    *,
    fallback_default: bool = True,
) -> TenantSettingsSchema:
    """Load and validate tenant settings, optionally falling back to defaults."""
    record = access.get(TenantSettings, access.tenant_id)
    if record is None:
        if fallback_default:
            return TenantSettingsSchema()
        raise RiskConfigurationNotFound("Tenant risk settings are unavailable.")
    return TenantSettingsSchema.model_validate(record.settings)


def derive_promise_status_as_of(
    *,
    promised_amount: Decimal,
    promise_date: date,
    payments: Iterable[PaymentLike],
    grace_days: int,
    reference_date: date,
    promise_created_date: date | None = None,
    invoice_date: date | None = None,
) -> tuple[PromiseStatus, date | None]:
    """Derive a promise's status and resolution date as of reference_date.

    Only payments on or before min(deadline, reference_date) are eligible.
    When promise_created_date is provided:
    - If promise_created_date <= promise_date: only post-promise payments
      (payment_date >= promise_created_date) count toward keeping the promise.
    - If promise_created_date > promise_date (legacy/imported or retroactive
      promise): fall back to payment_date >= invoice_date (if provided).
    Broken promises return ("broken", promise_date + timedelta(days=grace_days))
    so both core/risk.py and core/forecast.py consume a consistent resolution date.
    """
    try:
        deadline = promise_date + timedelta(days=grace_days)
    except OverflowError as exc:
        raise ValueError("Promise date is out of supported range.") from exc

    min_payment_date: date | None
    if promise_created_date is not None:
        if promise_created_date <= promise_date:
            min_payment_date = promise_created_date
        else:
            min_payment_date = invoice_date
    else:
        min_payment_date = invoice_date

    max_payment_date = min(deadline, reference_date)
    ordered_payments = sorted(
        (
            payment
            for payment in payments
            if payment.payment_date <= max_payment_date
            and (min_payment_date is None or payment.payment_date >= min_payment_date)
        ),
        key=lambda payment: payment.payment_date,
    )

    cumulative = Decimal("0.00")
    for payment in ordered_payments:
        cumulative += payment.amount
        if cumulative >= promised_amount:
            return "kept", payment.payment_date

    if reference_date <= deadline:
        return "pending", None
    return "broken", deadline


def build_financial_data(
    *,
    invoices: Sequence[Invoice],
    payments: Sequence[Payment],
    promises: Sequence[PromiseToPay],
    report_date: date,
    grace_days: int = 2,
) -> LoadedFinancialData:
    """Apply canonical D45 cutoffs, integrity checks, and as-of promise derivation."""
    all_invoices = tuple(invoices)
    invoice_by_id = {invoice.id: invoice for invoice in all_invoices}

    eligible_invoices_list = [
        invoice for invoice in all_invoices if invoice.invoice_date <= report_date
    ]
    invoice_inputs_list = [
        InvoiceInput(
            customer_id=str(invoice.customer_id),
            invoice_number=invoice.invoice_number,
            invoice_date=invoice.invoice_date,
            due_date=invoice.due_date,
            amount=invoice.amount,
            status=cast(InvoiceStatus, invoice.status),
        )
        for invoice in eligible_invoices_list
    ]

    invoices_by_customer_mut: dict[UUID, list[Invoice]] = {}
    for invoice in eligible_invoices_list:
        invoices_by_customer_mut.setdefault(invoice.customer_id, []).append(invoice)

    eligible_payments_list: list[Payment] = []
    payment_inputs_list: list[PaymentInput] = []
    payments_by_invoice_mut: dict[UUID, list[Payment]] = {}
    payments_by_customer_mut: dict[UUID, list[Payment]] = {}

    for payment in payments:
        # D45 cutoff: skip future payments BEFORE relationship checks.
        if payment.payment_date > report_date:
            continue
        invoice = invoice_by_id.get(payment.invoice_id)
        if invoice is None:
            raise FinancialDataIntegrityError(
                "payment_missing_invoice",
                "A payment references an invoice that is unavailable in the tenant.",
            )
        # D45 cutoff: skip payments on future-dated invoices BEFORE customer match check.
        if invoice.invoice_date > report_date:
            continue
        if payment.customer_id != invoice.customer_id:
            raise FinancialDataIntegrityError(
                "payment_customer_mismatch",
                "A payment's customer does not match its linked invoice.",
            )
        eligible_payments_list.append(payment)
        payments_by_invoice_mut.setdefault(invoice.id, []).append(payment)
        payments_by_customer_mut.setdefault(payment.customer_id, []).append(payment)
        payment_inputs_list.append(
            PaymentInput(
                customer_id=str(payment.customer_id),
                invoice_number=invoice.invoice_number,
                payment_date=payment.payment_date,
                amount=payment.amount,
            )
        )

    eligible_promises_list: list[PromiseToPay] = []
    derived_promises_list: list[DerivedPromiseRecord] = []
    forecast_promise_inputs_list: list[ForecastPromiseInput] = []
    risk_promise_inputs_mut: dict[UUID, list[RiskPromiseInput]] = {}
    promises_by_customer_mut: dict[UUID, list[PromiseToPay]] = {}
    derived_promises_by_customer_mut: dict[UUID, list[DerivedPromiseRecord]] = {}

    for promise in promises:
        created_at = getattr(promise, "created_at", None)
        created_date = created_at.date() if created_at is not None else None
        # D45 cutoff: skip future-created promises BEFORE relationship checks.
        if created_date is not None and created_date > report_date:
            continue
        invoice = invoice_by_id.get(promise.invoice_id)
        if invoice is None:
            raise FinancialDataIntegrityError(
                "promise_missing_invoice",
                "A promise references an invoice that is unavailable in the tenant.",
            )
        # D45 cutoff: skip promises on future-dated invoices BEFORE customer match check.
        if invoice.invoice_date > report_date:
            continue
        if promise.customer_id != invoice.customer_id:
            raise FinancialDataIntegrityError(
                "promise_customer_mismatch",
                "A promise's customer does not match its linked invoice.",
            )

        invoice_payments = payments_by_invoice_mut.get(invoice.id, ())
        derived_status, resolved_date = derive_promise_status_as_of(
            promised_amount=promise.promised_amount,
            promise_date=promise.promise_date,
            payments=invoice_payments,
            grace_days=grace_days,
            reference_date=report_date,
            promise_created_date=created_date,
            invoice_date=invoice.invoice_date,
        )
        derived = DerivedPromiseRecord(
            promise=promise,
            invoice=invoice,
            status=derived_status,
            resolved_date=resolved_date,
        )
        eligible_promises_list.append(promise)
        derived_promises_list.append(derived)
        promises_by_customer_mut.setdefault(promise.customer_id, []).append(promise)
        derived_promises_by_customer_mut.setdefault(promise.customer_id, []).append(
            derived
        )
        forecast_promise_inputs_list.append(
            ForecastPromiseInput(
                customer_id=str(promise.customer_id),
                invoice_number=invoice.invoice_number,
                promised_amount=promise.promised_amount,
                promise_date=promise.promise_date,
                status=derived_status,
                resolved_at=resolved_date,
            )
        )
        risk_promise_inputs_mut.setdefault(promise.customer_id, []).append(
            RiskPromiseInput(
                status=derived_status,
                promise_date=promise.promise_date,
                resolved_at=derived.resolved_at,
            )
        )

    return LoadedFinancialData(
        report_date=report_date,
        grace_days=grace_days,
        all_invoices=all_invoices,
        eligible_invoices=tuple(eligible_invoices_list),
        invoice_by_id=invoice_by_id,
        invoice_inputs=tuple(invoice_inputs_list),
        eligible_payments=tuple(eligible_payments_list),
        payment_inputs=tuple(payment_inputs_list),
        payments_by_invoice={
            inv_id: tuple(items) for inv_id, items in payments_by_invoice_mut.items()
        },
        eligible_promises=tuple(eligible_promises_list),
        derived_promises=tuple(derived_promises_list),
        forecast_promise_inputs=tuple(forecast_promise_inputs_list),
        risk_promise_inputs_by_customer={
            cid: tuple(items) for cid, items in risk_promise_inputs_mut.items()
        },
        invoices_by_customer={
            cid: tuple(items) for cid, items in invoices_by_customer_mut.items()
        },
        payments_by_customer={
            cid: tuple(items) for cid, items in payments_by_customer_mut.items()
        },
        promises_by_customer={
            cid: tuple(items) for cid, items in promises_by_customer_mut.items()
        },
        derived_promises_by_customer={
            cid: tuple(items) for cid, items in derived_promises_by_customer_mut.items()
        },
    )


def load_financial_data(
    access: TenantScopedDataAccess,
    report_date: date,
    *,
    customer_ids: Sequence[UUID] | None = None,
    include_promises: bool = True,
    grace_days: int | None = None,
    settings: TenantSettingsSchema | None = None,
) -> LoadedFinancialData:
    """Load tenant- or customer-scoped invoices, payments, and promises in O(1) queries."""
    resolved_grace_days: int
    if grace_days is not None:
        resolved_grace_days = grace_days
    elif settings is not None:
        resolved_grace_days = settings.promise_grace_days
    elif include_promises:
        resolved_grace_days = load_tenant_settings(
            access,
            fallback_default=True,
        ).promise_grace_days
    else:
        resolved_grace_days = 2

    if customer_ids is not None:
        unique_ids = list(dict.fromkeys(customer_ids))
        if not unique_ids:
            return build_financial_data(
                invoices=(),
                payments=(),
                promises=(),
                report_date=report_date,
                grace_days=resolved_grace_days,
            )
        if len(unique_ids) == 1:
            cid = unique_ids[0]
            invoices = access.list(Invoice, Invoice.customer_id == cid)
            payments = access.list(Payment, Payment.customer_id == cid)
            promises = (
                access.list(PromiseToPay, PromiseToPay.customer_id == cid)
                if include_promises
                else []
            )
        else:
            invoices = access.list(Invoice, Invoice.customer_id.in_(unique_ids))
            payments = access.list(Payment, Payment.customer_id.in_(unique_ids))
            promises = (
                access.list(PromiseToPay, PromiseToPay.customer_id.in_(unique_ids))
                if include_promises
                else []
            )
    else:
        invoices = access.list(Invoice)
        payments = access.list(Payment)
        promises = access.list(PromiseToPay) if include_promises else []

    return build_financial_data(
        invoices=invoices,
        payments=payments,
        promises=promises,
        report_date=report_date,
        grace_days=resolved_grace_days,
    )


def calculate_opening_ar(
    financial_data: LoadedFinancialData,
    period_start: date,
) -> Decimal:
    """Calculate exact opening AR as of period_start - 1 day from preloaded data."""
    if period_start <= date.min:
        return ZERO
    opening_date = period_start - timedelta(days=1)
    opening_ar = ZERO
    for invoice in financial_data.eligible_invoices:
        if invoice.invoice_date > opening_date:
            continue
        paid_by_opening = sum(
            (
                payment.amount
                for payment in financial_data.payments_by_invoice.get(invoice.id, ())
                if payment.payment_date <= opening_date
            ),
            ZERO,
        )
        opening_ar += max(invoice.amount - paid_by_opening, ZERO)
    return opening_ar


def resolve_user_names(
    access: TenantScopedDataAccess,
    user_ids: Iterable[UUID | None],
) -> dict[UUID, str]:
    """Batch-resolve tenant user display names in at most one query."""
    unique_ids = list(
        dict.fromkeys(user_id for user_id in user_ids if user_id is not None)
    )
    if not unique_ids:
        return {}
    if len(unique_ids) == 1:
        user = access.get(User, unique_ids[0])
        return {user.id: user.name} if user is not None else {}
    users = access.list(User, User.id.in_(unique_ids))
    return {user.id: user.name for user in users}
