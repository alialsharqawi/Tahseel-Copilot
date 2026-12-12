from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID

from configuration.schemas import TenantSettingsSchema
from core.priority import (
    PriorityCandidate,
    PriorityUrgencySettings,
    SuggestedAction,
    UrgencyReason,
    calculate_priorities,
    calculate_urgency,
    choose_suggested_action,
    requires_manager_review,
)
from core.receivables import (
    InvoiceInput,
    PaymentInput,
    calculate_receivables,
)
from core.risk import RiskScoreResult
from db.models import (
    Customer,
    CustomerNote,
    DraftVersion,
    Recommendation,
)
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import (
    FinancialDataIntegrityError,
    LoadedFinancialData,
    load_financial_data,
    load_tenant_settings,
    to_calendar_date,
)
from services.risk import (
    RiskConfigurationNotFound,
    calculate_customer_risk_from_records,
)

InvoiceStatus = Literal["open", "paid", "disputed"]


class PriorityDataIntegrityError(ValueError):
    """Raised when a tenant-scoped record references a mismatched customer."""


@dataclass(frozen=True)
class CollectionQueueItem:
    customer_id: UUID
    customer_name: str
    tier: str
    risk_score: int
    risk_level: str
    overdue_exposure: Decimal
    max_days_overdue: int
    urgency_multiplier: Decimal
    urgency_reasons: tuple[UrgencyReason, ...]
    priority: int
    suggested_action: SuggestedAction
    requires_manager_review: bool
    raw_priority: Decimal
    credit_balance: Decimal = Decimal("0")


def calculate_collection_queue(
    access: TenantScopedDataAccess,
    customers: list[Customer],
    report_date: date,
    *,
    preloaded_settings: TenantSettingsSchema | None = None,
    preloaded_financial_data: LoadedFinancialData | None = None,
    preloaded_risk_results: dict[UUID, RiskScoreResult] | None = None,
) -> tuple[CollectionQueueItem, ...]:
    if not customers:
        return ()

    settings = (
        preloaded_settings
        if preloaded_settings is not None
        else load_tenant_settings(access, fallback_default=False)
    )
    priority_settings = _priority_urgency_settings(settings)
    customer_ids = [customer.id for customer in customers]
    customer_id_set = set(customer_ids)

    if preloaded_financial_data is not None:
        financial_data = preloaded_financial_data
        scoped_invoices = [
            invoice
            for invoice in financial_data.eligible_invoices
            if invoice.customer_id in customer_id_set
        ]
        scoped_payments = [
            payment
            for payment in financial_data.eligible_payments
            if payment.customer_id in customer_id_set
        ]
        invoice_inputs = [
            InvoiceInput(
                customer_id=str(invoice.customer_id),
                invoice_number=invoice.invoice_number,
                invoice_date=invoice.invoice_date,
                due_date=invoice.due_date,
                amount=invoice.amount,
                status=cast(InvoiceStatus, invoice.status),
            )
            for invoice in scoped_invoices
        ]
        payment_inputs = [
            PaymentInput(
                customer_id=str(payment.customer_id),
                invoice_number=financial_data.invoice_by_id[
                    payment.invoice_id
                ].invoice_number,
                payment_date=payment.payment_date,
                amount=payment.amount,
            )
            for payment in scoped_payments
        ]
    else:
        try:
            financial_data = load_financial_data(
                access,
                report_date,
                customer_ids=customer_ids,
                settings=settings,
            )
        except FinancialDataIntegrityError as exc:
            raise PriorityDataIntegrityError(str(exc)) from exc
        scoped_invoices = list(financial_data.eligible_invoices)
        invoice_inputs = list(financial_data.invoice_inputs)
        payment_inputs = list(financial_data.payment_inputs)

    invoice_by_key = {
        (str(invoice.customer_id), invoice.invoice_number): invoice
        for invoice in scoped_invoices
    }

    receivables = calculate_receivables(
        invoices=invoice_inputs,
        payments=payment_inputs,
        report_date=report_date,
        period_start=report_date,
        period_end=report_date,
        opening_ar=Decimal("0"),
    )
    overdue_by_customer: dict[UUID, tuple[Decimal, int, list[date]]] = {}
    credit_balance_by_customer: dict[UUID, Decimal] = {}
    for result in receivables.invoice_results:
        customer_id = UUID(result.customer_id)
        if result.credit_balance > Decimal("0"):
            credit_balance_by_customer[customer_id] = (
                credit_balance_by_customer.get(customer_id, Decimal("0"))
                + result.credit_balance
            )
        if (
            result.disputed
            or result.balance <= Decimal("0")
            or result.days_overdue is None
            or result.days_overdue <= 0
        ):
            continue
        exposure, max_days, due_dates = overdue_by_customer.get(
            customer_id,
            (Decimal("0"), 0, []),
        )
        invoice = invoice_by_key.get((result.customer_id, result.invoice_number))
        if invoice is None:
            raise PriorityDataIntegrityError(
                "A calculated invoice could not be matched to its source record."
            )
        overdue_by_customer[customer_id] = (
            exposure + result.balance,
            max(max_days, result.days_overdue),
            [*due_dates, invoice.due_date],
        )

    eligible_customers = [
        customer for customer in customers if customer.id in overdue_by_customer
    ]
    if not eligible_customers:
        return ()

    eligible_customer_ids = [customer.id for customer in eligible_customers]
    notes = access.list(
        CustomerNote, CustomerNote.customer_id.in_(eligible_customer_ids)
    )
    recommendations = access.list(
        Recommendation,
        Recommendation.customer_id.in_(eligible_customer_ids),
    )
    tz_name = settings.timezone
    relevant_recommendation_ids = [
        recommendation.id
        for recommendation in recommendations
        if recommendation.action in {"EMAIL", "WHATSAPP"}
        and recommendation.status in {"approved", "edited"}
        and recommendation.decided_at is not None
        and to_calendar_date(recommendation.decided_at, tz_name) <= report_date
    ]
    drafts = (
        access.list(
            DraftVersion,
            DraftVersion.recommendation_id.in_(relevant_recommendation_ids),
        )
        if relevant_recommendation_ids
        else []
    )
    draft_recommendation_ids = {
        draft.recommendation_id
        for draft in drafts
        if to_calendar_date(draft.created_at, tz_name) <= report_date
    }

    last_contact_by_customer: dict[UUID, date] = {}
    for note in notes:
        note_date = to_calendar_date(note.created_at, tz_name)
        if note_date <= report_date:
            _update_latest_date(last_contact_by_customer, note.customer_id, note_date)
    for recommendation in recommendations:
        if (
            recommendation.action not in {"EMAIL", "WHATSAPP"}
            or recommendation.status not in {"approved", "edited"}
            or recommendation.decided_at is None
            or to_calendar_date(recommendation.decided_at, tz_name) > report_date
            or recommendation.id not in draft_recommendation_ids
        ):
            continue
        _update_latest_date(
            last_contact_by_customer,
            recommendation.customer_id,
            to_calendar_date(recommendation.decided_at, tz_name),
        )

    risk_results: dict[UUID, RiskScoreResult] = {}
    for customer in eligible_customers:
        if preloaded_risk_results is not None and customer.id in preloaded_risk_results:
            risk_results[customer.id] = preloaded_risk_results[customer.id]
        else:
            risk_results[customer.id] = calculate_customer_risk_from_records(
                customer_id=customer.id,
                report_date=report_date,
                settings=settings,
                financial_data=financial_data,
            )

    candidates: list[PriorityCandidate] = []
    urgency_by_customer = {}
    action_by_customer = {}
    review_by_customer = {}
    for customer in eligible_customers:
        exposure, max_days, due_dates = overdue_by_customer[customer.id]
        broken_promise_dates: list[date] = []
        pending_promise_dates: list[date] = []
        has_pending_within_grace = False
        for derived in financial_data.derived_promises_by_customer.get(customer.id, ()):
            if derived.invoice.status == "disputed":
                continue
            if derived.status == "broken" and derived.resolved_date is not None:
                broken_promise_dates.append(derived.resolved_date)
            elif derived.status == "pending":
                pending_promise_dates.append(derived.promise.promise_date)
                if (
                    derived.promise.promise_date
                    + timedelta(days=settings.promise_grace_days)
                    >= report_date
                ):
                    has_pending_within_grace = True

        urgency = calculate_urgency(
            report_date=report_date,
            overdue_invoice_due_dates=due_dates,
            broken_promise_event_dates=broken_promise_dates,
            pending_promise_dates=pending_promise_dates,
            last_contact_date=last_contact_by_customer.get(customer.id),
            settings=priority_settings,
        )
        risk = risk_results[customer.id]
        candidates.append(
            PriorityCandidate(
                customer_id=str(customer.id),
                risk_score=risk.score,
                overdue_exposure=exposure,
                urgency_multiplier=urgency.multiplier,
            )
        )
        urgency_by_customer[customer.id] = urgency
        action_by_customer[customer.id] = choose_suggested_action(
            tier=customer.tier,
            risk_level=risk.level,
            max_days_overdue=max_days,
            has_pending_promise_within_grace=has_pending_within_grace,
            preferred_channel=customer.preferred_channel,
            manager_escalation_days=settings.escalation_trigger_days[-1],
        )
        review_by_customer[customer.id] = requires_manager_review(
            max_days,
            first_escalation_trigger_days=settings.escalation_trigger_days[0],
        )

    priority_results = calculate_priorities(candidates)
    priority_by_customer = {
        UUID(result.customer_id): result for result in priority_results
    }
    items = [
        CollectionQueueItem(
            customer_id=customer.id,
            customer_name=customer.name,
            tier=customer.tier,
            risk_score=risk_results[customer.id].score,
            risk_level=risk_results[customer.id].level,
            overdue_exposure=overdue_by_customer[customer.id][0],
            max_days_overdue=overdue_by_customer[customer.id][1],
            urgency_multiplier=urgency_by_customer[customer.id].multiplier,
            urgency_reasons=urgency_by_customer[customer.id].reasons,
            priority=priority_by_customer[customer.id].priority,
            suggested_action=action_by_customer[customer.id],
            requires_manager_review=review_by_customer[customer.id],
            raw_priority=priority_by_customer[customer.id].raw_priority,
            credit_balance=credit_balance_by_customer.get(customer.id, Decimal("0")),
        )
        for customer in eligible_customers
    ]
    return tuple(
        sorted(
            items,
            key=lambda item: (
                -item.priority,
                -item.raw_priority,
                item.customer_name.casefold(),
                str(item.customer_id),
            ),
        )
    )


def _priority_urgency_settings(
    settings: TenantSettingsSchema,
) -> PriorityUrgencySettings:
    urgency = settings.urgency
    return PriorityUrgencySettings(
        broken_promise_multiplier=Decimal(str(urgency.broken_promise_multiplier)),
        broken_promise_window_days=urgency.broken_promise_window_days,
        escalation_crossing_multiplier=Decimal(
            str(urgency.escalation_crossing_multiplier)
        ),
        escalation_crossing_window_days=urgency.escalation_crossing_window_days,
        upcoming_promise_multiplier=Decimal(str(urgency.upcoming_promise_multiplier)),
        upcoming_promise_window_days=urgency.upcoming_promise_window_days,
        no_contact_multiplier=Decimal(str(urgency.no_contact_multiplier)),
        follow_up_interval_days=urgency.follow_up_interval_days,
        default_multiplier=Decimal(str(urgency.default_multiplier)),
        escalation_trigger_days=settings.escalation_trigger_days,
    )


def _update_latest_date(
    latest_by_customer: dict[UUID, date],
    customer_id: UUID,
    candidate_date: date,
) -> None:
    if candidate_date > latest_by_customer.get(customer_id, date.min):
        latest_by_customer[customer_id] = candidate_date


__all__ = [
    "CollectionQueueItem",
    "PriorityDataIntegrityError",
    "RiskConfigurationNotFound",
    "calculate_collection_queue",
]
