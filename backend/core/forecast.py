from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from typing import Iterable, Literal

from core.receivables import (
    InvoiceInput,
    InvoiceResult,
    PaymentInput,
    ReceivablesResult,
    calculate_receivables,
)


ZERO = Decimal("0")
ONE = Decimal("1")
TWO = Decimal("2")
FOUR = Decimal("4")
WILSON_Z = Decimal("1.645")
WILSON_PRECISION = 50
CUSTOMER_PAYMENT_HISTORY_MINIMUM = 5
TENANT_PAYMENT_HISTORY_MINIMUM = 20
CUSTOMER_PROMISE_HISTORY_MINIMUM = 5
TENANT_PROMISE_HISTORY_MINIMUM = 20
HISTORY_DAYS = 365
CONFIDENCE_HIGH_MINIMUM_N = 30
CONFIDENCE_MEDIUM_MINIMUM_N = 10
CONFIDENCE_HIGH_MAXIMUM_WIDTH = Decimal("0.25")
CONFIDENCE_MEDIUM_MAXIMUM_WIDTH = Decimal("0.50")


class ForecastValidationError(ValueError):
    """Invalid input for the pure forecast engine."""


@dataclass(frozen=True)
class PromiseInput:
    customer_id: str
    invoice_number: str
    promised_amount: Decimal
    promise_date: date
    status: Literal["pending", "kept", "broken"]
    resolved_at: date | None


@dataclass(frozen=True)
class ProbabilityEstimate:
    successes: int
    outcomes: int
    point: Decimal
    low: Decimal
    high: Decimal


@dataclass(frozen=True)
class ForecastResult:
    as_of: date
    window_days: int
    window_start: date
    window_end: date
    availability: Literal["available", "unavailable"]
    low: Decimal | None
    expected: Decimal | None
    high: Decimal | None
    confidence: Literal["high", "medium", "low"] | None
    excluded_disputed_amount: Decimal
    unavailable_reason: Literal["insufficient_history"] | None


def wilson_interval(successes: int, outcomes: int) -> ProbabilityEstimate:
    """Calculate the approved two-sided 90% Wilson probability interval."""
    if (
        isinstance(successes, bool)
        or isinstance(outcomes, bool)
        or not isinstance(successes, int)
        or not isinstance(outcomes, int)
    ):
        raise ForecastValidationError("Wilson evidence counts must be integers")
    if outcomes <= 0:
        raise ForecastValidationError("Wilson outcomes must be positive")
    if successes < 0 or successes > outcomes:
        raise ForecastValidationError("Wilson successes must be within outcomes")

    with localcontext() as context:
        context.prec = WILSON_PRECISION
        n = Decimal(outcomes)
        z_squared = WILSON_Z * WILSON_Z
        p = Decimal(successes) / n
        denominator = ONE + z_squared / n
        center = (p + z_squared / (TWO * n)) / denominator
        half_width = (
            WILSON_Z
            * (
                p * (ONE - p) / n
                + z_squared / (FOUR * n * n)
            ).sqrt()
            / denominator
        )
        low = max(ZERO, center - half_width)
        high = min(ONE, center + half_width)

    return ProbabilityEstimate(
        successes=successes,
        outcomes=outcomes,
        point=p,
        low=low,
        high=high,
    )


def _normalise_resolved_date(resolved_at: date | datetime | None) -> date | None:
    if resolved_at is None:
        return None
    if isinstance(resolved_at, datetime):
        return resolved_at.date()
    if isinstance(resolved_at, date):
        return resolved_at
    return None


def _validate_forecast_input(
    *,
    as_of: date,
    window_days: int,
    invoices: Iterable[InvoiceInput],
    payments: Iterable[PaymentInput],
    promises: Iterable[PromiseInput],
) -> tuple[list[InvoiceInput], list[PaymentInput], list[PromiseInput]]:
    if not isinstance(as_of, date) or isinstance(as_of, datetime):
        raise ForecastValidationError("as_of must be a date")
    if (
        isinstance(window_days, bool)
        or not isinstance(window_days, int)
        or window_days not in (7, 30)
    ):
        raise ForecastValidationError("window_days must be 7 or 30")

    invoice_list = list(invoices)
    payment_list = list(payments)
    promise_list = list(promises)
    for promise in promise_list:
        if not isinstance(promise.promised_amount, Decimal):
            raise ForecastValidationError("promised_amount must be a Decimal")
        if not promise.promised_amount.is_finite():
            raise ForecastValidationError("promised_amount must be finite")
        if promise.promised_amount.as_tuple().exponent < -2:
            raise ForecastValidationError(
                "promised_amount must not have more than two fractional digits"
            )
        if promise.promised_amount <= ZERO:
            raise ForecastValidationError("promised_amount must be greater than zero")
        if not isinstance(promise.promise_date, date) or isinstance(
            promise.promise_date, datetime
        ):
            raise ForecastValidationError("promise_date must be a date")
        if promise.resolved_at is not None:
            resolved_at = _normalise_resolved_date(promise.resolved_at)
            if resolved_at is None:
                raise ForecastValidationError("resolved_at must be a date")
        if promise.status not in ("pending", "kept", "broken"):
            raise ForecastValidationError(
                "promise status must be pending, kept, or broken"
            )
    return invoice_list, payment_list, promise_list


def _receivables_at(
    *,
    invoices: list[InvoiceInput],
    payments: list[PaymentInput],
    report_date: date,
) -> ReceivablesResult:
    return calculate_receivables(
        invoices=invoices,
        payments=payments,
        report_date=report_date,
        period_start=report_date,
        period_end=report_date,
        opening_ar=ZERO,
    )


def _find_invoice_result(
    receivables: ReceivablesResult,
    *,
    customer_id: str,
    invoice_number: str,
) -> InvoiceResult | None:
    for invoice_result in receivables.invoice_results:
        if (
            invoice_result.customer_id == customer_id
            and invoice_result.invoice_number == invoice_number
        ):
            return invoice_result
    return None


def _payment_probability(
    *,
    target_invoice: InvoiceInput,
    invoices: list[InvoiceInput],
    payments: list[PaymentInput],
    as_of: date,
    window_days: int,
    customer_id: str | None,
) -> ProbabilityEstimate | None:
    elapsed = as_of - target_invoice.due_date
    historical_lower_bound = as_of - timedelta(days=HISTORY_DAYS)
    successes = 0
    eligible_outcomes = 0

    for historic_invoice in invoices:
        if customer_id is not None and historic_invoice.customer_id != customer_id:
            continue
        if not (
            historical_lower_bound
            <= historic_invoice.due_date
            < as_of
        ):
            continue

        aligned_date = historic_invoice.due_date + elapsed
        if aligned_date + timedelta(days=window_days) > as_of:
            continue
        if historic_invoice.invoice_date > aligned_date:
            continue

        at_aligned = _receivables_at(
            invoices=invoices,
            payments=payments,
            report_date=aligned_date,
        )
        aligned_result = _find_invoice_result(
            at_aligned,
            customer_id=historic_invoice.customer_id,
            invoice_number=historic_invoice.invoice_number,
        )
        if aligned_result is None or aligned_result.balance <= ZERO:
            continue

        aligned_end = aligned_date + timedelta(days=window_days)
        at_end = _receivables_at(
            invoices=invoices,
            payments=payments,
            report_date=aligned_end,
        )
        end_result = _find_invoice_result(
            at_end,
            customer_id=historic_invoice.customer_id,
            invoice_number=historic_invoice.invoice_number,
        )
        if end_result is None:
            continue

        eligible_outcomes += 1
        if end_result.balance == ZERO:
            successes += 1

    minimum = (
        CUSTOMER_PAYMENT_HISTORY_MINIMUM
        if customer_id is not None
        else TENANT_PAYMENT_HISTORY_MINIMUM
    )
    if eligible_outcomes < minimum:
        return None
    return wilson_interval(successes, eligible_outcomes)


def _promise_keep_probability(
    *,
    promises: list[PromiseInput],
    as_of: date,
    customer_id: str | None,
) -> ProbabilityEstimate | None:
    lower_bound = as_of - timedelta(days=HISTORY_DAYS)
    kept = 0
    broken = 0
    for promise in promises:
        if customer_id is not None and promise.customer_id != customer_id:
            continue
        resolved_at = _normalise_resolved_date(promise.resolved_at)
        if resolved_at is None:
            continue
        if not lower_bound <= resolved_at <= as_of:
            continue
        if promise.status == "kept":
            kept += 1
        elif promise.status == "broken":
            broken += 1

    resolved_count = kept + broken
    minimum = (
        CUSTOMER_PROMISE_HISTORY_MINIMUM
        if customer_id is not None
        else TENANT_PROMISE_HISTORY_MINIMUM
    )
    if resolved_count < minimum:
        return None
    return wilson_interval(kept, resolved_count)


def _confidence(
    *,
    evidence_count: int,
    low: Decimal,
    high: Decimal,
    non_disputed_open_balance: Decimal,
) -> Literal["high", "medium", "low"]:
    if non_disputed_open_balance <= ZERO:
        return "low"
    with localcontext() as context:
        context.prec = WILSON_PRECISION
        width = (high - low) / non_disputed_open_balance

    if (
        evidence_count >= CONFIDENCE_HIGH_MINIMUM_N
        and width <= CONFIDENCE_HIGH_MAXIMUM_WIDTH
    ):
        return "high"
    if (
        evidence_count >= CONFIDENCE_MEDIUM_MINIMUM_N
        and width <= CONFIDENCE_MEDIUM_MAXIMUM_WIDTH
    ):
        return "medium"
    return "low"


def calculate_forecast(
    *,
    invoices: Iterable[InvoiceInput],
    payments: Iterable[PaymentInput],
    promises: Iterable[PromiseInput],
    as_of: date,
    window_days: int,
) -> ForecastResult:
    """Calculate an approved D46 cash forecast without database or API dependencies."""
    invoice_list, payment_list, promise_list = _validate_forecast_input(
        as_of=as_of,
        window_days=window_days,
        invoices=invoices,
        payments=payments,
        promises=promises,
    )

    window_start = as_of + timedelta(days=1)
    window_end = as_of + timedelta(days=window_days)

    at_as_of = _receivables_at(
        invoices=invoice_list,
        payments=payment_list,
        report_date=as_of,
    )
    non_disputed_open_balance = ZERO
    excluded_disputed_amount = ZERO
    target_invoices: list[tuple[InvoiceInput, Decimal]] = []

    invoice_by_key = {
        (invoice.customer_id, invoice.invoice_number): invoice
        for invoice in invoice_list
        if invoice.invoice_date <= as_of
    }
    for invoice in invoice_list:
        if invoice.invoice_date > as_of:
            continue
        invoice_result = _find_invoice_result(
            at_as_of,
            customer_id=invoice.customer_id,
            invoice_number=invoice.invoice_number,
        )
        if invoice_result is None:
            continue
        balance = invoice_result.balance
        if balance <= ZERO:
            continue
        if invoice_result.disputed:
            excluded_disputed_amount += balance
        else:
            non_disputed_open_balance += balance
            target_invoices.append((invoice_by_key[(invoice.customer_id, invoice.invoice_number)], balance))

    if non_disputed_open_balance == ZERO:
        return ForecastResult(
            as_of=as_of,
            window_days=window_days,
            window_start=window_start,
            window_end=window_end,
            availability="available",
            low=ZERO,
            expected=ZERO,
            high=ZERO,
            confidence=None,
            excluded_disputed_amount=excluded_disputed_amount,
            unavailable_reason=None,
        )

    low_total = ZERO
    expected_total = ZERO
    high_total = ZERO
    smallest_evidence_count: int | None = None

    with localcontext() as context:
        context.prec = WILSON_PRECISION

        for target_invoice, balance in target_invoices:
            invoice_probability = _payment_probability(
                target_invoice=target_invoice,
                invoices=invoice_list,
                payments=payment_list,
                as_of=as_of,
                window_days=window_days,
                customer_id=target_invoice.customer_id,
            )
            if invoice_probability is None:
                invoice_probability = _payment_probability(
                    target_invoice=target_invoice,
                    invoices=invoice_list,
                    payments=payment_list,
                    as_of=as_of,
                    window_days=window_days,
                    customer_id=None,
                )
            if invoice_probability is None:
                return ForecastResult(
                    as_of=as_of,
                    window_days=window_days,
                    window_start=window_start,
                    window_end=window_end,
                    availability="unavailable",
                    low=None,
                    expected=None,
                    high=None,
                    confidence=None,
                    excluded_disputed_amount=excluded_disputed_amount,
                    unavailable_reason="insufficient_history",
                )

            customer_promise_probability = _promise_keep_probability(
                promises=promise_list,
                as_of=as_of,
                customer_id=target_invoice.customer_id,
            )
            tenant_promise_probability = _promise_keep_probability(
                promises=promise_list,
                as_of=as_of,
                customer_id=None,
            )
            promise_probability = (
                customer_promise_probability or tenant_promise_probability
            )

            remaining_balance = balance
            allocated_promises: list[
                tuple[Decimal, ProbabilityEstimate]
            ] = []

            linked_pending_promises = sorted(
                (
                    promise
                    for promise in promise_list
                    if promise.customer_id == target_invoice.customer_id
                    and promise.invoice_number == target_invoice.invoice_number
                    and promise.status == "pending"
                    and promise.promise_date > as_of
                    and window_start
                    <= promise.promise_date
                    <= window_end
                ),
                key=lambda promise: promise.promise_date,
            )
            for promise in linked_pending_promises:
                if remaining_balance <= ZERO:
                    break
                allocated_amount = min(promise.promised_amount, remaining_balance)
                if allocated_amount <= ZERO:
                    continue
                remaining_balance -= allocated_amount
                if window_start <= promise.promise_date <= window_end:
                    probability_for_tranche = (
                        promise_probability
                        if promise_probability is not None
                        else invoice_probability
                    )
                    allocated_promises.append(
                        (allocated_amount, probability_for_tranche)
                    )

            unpromised_balance = remaining_balance
            if unpromised_balance > ZERO:
                low_total += unpromised_balance * invoice_probability.low
                expected_total += unpromised_balance * invoice_probability.point
                high_total += unpromised_balance * invoice_probability.high
                evidence_count = invoice_probability.outcomes
                smallest_evidence_count = (
                    evidence_count
                    if smallest_evidence_count is None
                    else min(smallest_evidence_count, evidence_count)
                )

            for allocated_amount, probability in allocated_promises:
                low_total += allocated_amount * probability.low
                expected_total += allocated_amount * probability.point
                high_total += allocated_amount * probability.high
                evidence_count = probability.outcomes
                smallest_evidence_count = (
                    evidence_count
                    if smallest_evidence_count is None
                    else min(smallest_evidence_count, evidence_count)
                )

    confidence = _confidence(
        evidence_count=smallest_evidence_count or 0,
        low=low_total,
        high=high_total,
        non_disputed_open_balance=non_disputed_open_balance,
    )
    return ForecastResult(
        as_of=as_of,
        window_days=window_days,
        window_start=window_start,
        window_end=window_end,
        availability="available",
        low=low_total,
        expected=expected_total,
        high=high_total,
        confidence=confidence,
        excluded_disputed_amount=excluded_disputed_amount,
        unavailable_reason=None,
    )
