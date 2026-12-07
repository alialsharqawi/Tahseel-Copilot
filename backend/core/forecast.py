from __future__ import annotations
from bisect import bisect_right
from collections import defaultdict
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
OVER_90_COHORT_MIN_DAYS = 91
CONFIDENCE_HIGH_MINIMUM_N = 30
CONFIDENCE_MEDIUM_MINIMUM_N = 10
CONFIDENCE_HIGH_MAXIMUM_WIDTH = Decimal("0.25")
CONFIDENCE_MEDIUM_MAXIMUM_WIDTH = Decimal("0.50")


class ForecastValidationError(ValueError):
    """Invalid input for the pure forecast engine."""


class ForecastDateRangeError(ForecastValidationError):
    """Raised when as_of falls outside the supported forecast date range."""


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
    unforecasted_amount: Decimal
    unavailable_reason: Literal["insufficient_history"] | None
    forecasted_invoice_keys: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class BacktestHorizonResult:
    horizon_days: int
    mae: Decimal | None
    wape: Decimal | None
    interval_coverage: Decimal | None
    forecast_origins: tuple[date, ...]


@dataclass(frozen=True)
class BacktestResult:
    invoice_span_start: date | None
    invoice_span_end: date | None
    evaluation_boundary: date | None
    horizons: tuple[BacktestHorizonResult, ...]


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
            * (p * (ONE - p) / n + z_squared / (FOUR * n * n)).sqrt()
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
    try:
        _ = as_of + timedelta(days=window_days)
        _ = as_of - timedelta(days=HISTORY_DAYS)
    except OverflowError as exc:
        raise ForecastDateRangeError(
            "as_of date is out of supported forecast range"
        ) from exc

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


@dataclass(frozen=True)
class _PaymentBalanceSeries:
    payment_dates: tuple[date, ...]
    cumulative_amounts: tuple[Decimal, ...]


@dataclass(frozen=True)
class _PaymentBalanceIndex:
    series_by_invoice: dict[tuple[str, str], _PaymentBalanceSeries]

    def balance_at(
        self,
        invoice: InvoiceInput,
        report_date: date,
    ) -> Decimal | None:
        if invoice.invoice_date > report_date:
            return None

        series = self.series_by_invoice.get(
            (invoice.customer_id, invoice.invoice_number)
        )

        if series is None:
            paid = ZERO
        else:
            index = bisect_right(series.payment_dates, report_date)
            paid = series.cumulative_amounts[index - 1] if index > 0 else ZERO

        return max(invoice.amount - paid, ZERO)


def _build_payment_balance_index(
    payments: list[PaymentInput],
) -> _PaymentBalanceIndex:
    grouped: dict[tuple[str, str], list[PaymentInput]] = defaultdict(list)

    for payment in payments:
        grouped[(payment.customer_id, payment.invoice_number)].append(payment)

    series_by_invoice = {}

    for key, records in grouped.items():
        records.sort(key=lambda item: item.payment_date)

        dates = []
        cumulative = []
        total = ZERO

        for payment in records:
            total += payment.amount
            dates.append(payment.payment_date)
            cumulative.append(total)

        series_by_invoice[key] = _PaymentBalanceSeries(
            payment_dates=tuple(dates),
            cumulative_amounts=tuple(cumulative),
        )

    return _PaymentBalanceIndex(series_by_invoice=series_by_invoice)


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
    payment_balance_index: _PaymentBalanceIndex | None = None,
) -> ProbabilityEstimate | None:
    elapsed = as_of - target_invoice.due_date
    historical_lower_bound = as_of - timedelta(days=HISTORY_DAYS)
    successes = 0
    eligible_outcomes = 0

    for historic_invoice in invoices:
        if historic_invoice.status == "disputed":
            continue
        if customer_id is not None and historic_invoice.customer_id != customer_id:
            continue
        if not (historical_lower_bound <= historic_invoice.due_date < as_of):
            continue

        aligned_date = historic_invoice.due_date + elapsed
        if aligned_date + timedelta(days=window_days) > as_of:
            continue
        if historic_invoice.invoice_date > aligned_date:
            continue

        aligned_end = aligned_date + timedelta(days=window_days)

        if payment_balance_index is not None:
            aligned_balance = payment_balance_index.balance_at(
                historic_invoice, aligned_date
            )
            end_balance = payment_balance_index.balance_at(
                historic_invoice, aligned_end
            )

            if aligned_balance is None or aligned_balance <= ZERO:
                continue
            if end_balance is None:
                continue

            eligible_outcomes += 1
            if end_balance == ZERO:
                successes += 1
        else:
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


def _over_90_cohort_payment_probability(
    *,
    invoices: list[InvoiceInput],
    as_of: date,
    window_days: int,
    payment_balance_index: _PaymentBalanceIndex,
) -> ProbabilityEstimate | None:
    """Tenant Over 90 aging cohort fallback for invoices hitting the 365-day cliff."""
    historical_lower_bound = as_of - timedelta(days=HISTORY_DAYS)
    cohort_offset = timedelta(days=OVER_90_COHORT_MIN_DAYS)
    window_delta = timedelta(days=window_days)
    successes = 0
    eligible_outcomes = 0

    for historic_invoice in invoices:
        if historic_invoice.status == "disputed":
            continue
        if not (historical_lower_bound <= historic_invoice.due_date < as_of):
            continue
        cohort_date = historic_invoice.due_date + cohort_offset
        if cohort_date + window_delta > as_of:
            continue
        if historic_invoice.invoice_date > cohort_date:
            continue

        cohort_balance = payment_balance_index.balance_at(
            historic_invoice,
            cohort_date,
        )
        if cohort_balance is None or cohort_balance <= ZERO:
            continue
        end_balance = payment_balance_index.balance_at(
            historic_invoice,
            cohort_date + window_delta,
        )
        if end_balance is None:
            continue

        eligible_outcomes += 1
        if end_balance == ZERO:
            successes += 1

    if eligible_outcomes < TENANT_PAYMENT_HISTORY_MINIMUM:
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
    payment_balance_index = _build_payment_balance_index(payment_list)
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
            target_invoices.append(
                (invoice_by_key[(invoice.customer_id, invoice.invoice_number)], balance)
            )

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
            unforecasted_amount=ZERO,
            unavailable_reason=None,
            forecasted_invoice_keys=(),
        )

    low_total = ZERO
    expected_total = ZERO
    high_total = ZERO
    unforecasted_amount = ZERO
    forecasted_invoice_keys: list[tuple[str, str]] = []
    forecasted_balance = ZERO
    smallest_evidence_count: int | None = None
    used_cohort_fallback = False
    over_90_cohort_computed = False
    over_90_cohort_probability: ProbabilityEstimate | None = None

    tenant_promise_probability = _promise_keep_probability(
        promises=promise_list,
        as_of=as_of,
        customer_id=None,
    )
    customer_promise_prob_cache: dict[str, ProbabilityEstimate | None] = {}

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
                payment_balance_index=payment_balance_index,
            )
            if invoice_probability is None:
                invoice_probability = _payment_probability(
                    target_invoice=target_invoice,
                    invoices=invoice_list,
                    payments=payment_list,
                    as_of=as_of,
                    window_days=window_days,
                    customer_id=None,
                    payment_balance_index=payment_balance_index,
                )
            if (
                invoice_probability is None
                and (as_of - target_invoice.due_date).days >= OVER_90_COHORT_MIN_DAYS
            ):
                if not over_90_cohort_computed:
                    over_90_cohort_probability = _over_90_cohort_payment_probability(
                        invoices=invoice_list,
                        as_of=as_of,
                        window_days=window_days,
                        payment_balance_index=payment_balance_index,
                    )
                    over_90_cohort_computed = True
                if over_90_cohort_probability is not None:
                    invoice_probability = over_90_cohort_probability
                    used_cohort_fallback = True
            if invoice_probability is None:
                unforecasted_amount += balance
                continue

            forecasted_invoice_keys.append(
                (target_invoice.customer_id, target_invoice.invoice_number)
            )
            forecasted_balance += balance

            if target_invoice.customer_id not in customer_promise_prob_cache:
                customer_promise_prob_cache[target_invoice.customer_id] = (
                    _promise_keep_probability(
                        promises=promise_list,
                        as_of=as_of,
                        customer_id=target_invoice.customer_id,
                    )
                )
            customer_promise_probability = customer_promise_prob_cache[
                target_invoice.customer_id
            ]
            promise_probability = (
                customer_promise_probability or tenant_promise_probability
            )

            remaining_balance = balance
            allocated_promises: list[tuple[Decimal, ProbabilityEstimate]] = []

            linked_pending_promises = sorted(
                (
                    promise
                    for promise in promise_list
                    if promise.customer_id == target_invoice.customer_id
                    and promise.invoice_number == target_invoice.invoice_number
                    and promise.status == "pending"
                    and promise.promise_date > as_of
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
    if used_cohort_fallback:
        confidence = "low"

    if unforecasted_amount > ZERO:
        availability = "unavailable"
        low_value = expected_value = high_value = None
        confidence = None
    else:
        availability = "available"
        low_value = low_total
        expected_value = expected_total
        high_value = high_total

    return ForecastResult(
        as_of=as_of,
        window_days=window_days,
        window_start=window_start,
        window_end=window_end,
        availability=availability,
        low=low_value,
        expected=expected_value,
        high=high_value,
        confidence=confidence,
        excluded_disputed_amount=excluded_disputed_amount,
        unforecasted_amount=unforecasted_amount,
        unavailable_reason=(
            "insufficient_history" if unforecasted_amount > ZERO else None
        ),
        forecasted_invoice_keys=tuple(forecasted_invoice_keys),
    )


def _backtest_split_boundary(
    invoices: Iterable[InvoiceInput],
) -> tuple[date, date, date] | None:
    eligible_dates = [
        invoice.invoice_date
        for invoice in invoices
        if isinstance(invoice.invoice_date, date)
    ]
    if not eligible_dates:
        return None
    span_start = min(eligible_dates)
    span_end = max(eligible_dates)
    span_days = (span_end - span_start).days
    boundary = span_start + timedelta(days=(span_days * 70) // 100)
    return span_start, span_end, boundary


def _backtest_actual_cash_capped(
    *,
    invoices: list[InvoiceInput],
    payments: list[PaymentInput],
    origin: date,
    horizon_end: date,
    eligible_invoice_keys: set[tuple[str, str]] | None = None,
) -> Decimal:
    origin_receivables = _receivables_at(
        invoices=invoices,
        payments=payments,
        report_date=origin,
    )
    origin_by_number = {
        (item.customer_id, item.invoice_number): item
        for item in origin_receivables.invoice_results
        if not item.disputed and item.balance > ZERO
    }
    actual_by_invoice: dict[tuple[str, str], Decimal] = {}
    for payment in payments:
        if payment.payment_date <= origin or payment.payment_date > horizon_end:
            continue
        key = (payment.customer_id, payment.invoice_number)
        if key not in origin_by_number:
            continue
        if eligible_invoice_keys is not None and key not in eligible_invoice_keys:
            continue
        actual_by_invoice[key] = actual_by_invoice.get(key, ZERO) + payment.amount

    actual = ZERO
    for key, invoice_actual in actual_by_invoice.items():
        actual += min(invoice_actual, origin_by_number[key].balance)
    return actual


def _backtest_metrics(
    *,
    absolute_errors: list[Decimal],
    actuals: list[Decimal],
    interval_hits: list[bool],
) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    with localcontext() as context:
        context.prec = WILSON_PRECISION
        if absolute_errors:
            mae = sum(absolute_errors, ZERO) / Decimal(len(absolute_errors))
        else:
            mae = None

        actual_total = sum(actuals, ZERO)
        if actual_total == ZERO:
            wape = None
        else:
            wape = (
                sum(
                    (error for error in absolute_errors),
                    ZERO,
                )
                / actual_total
            )

        if interval_hits:
            coverage = Decimal(sum(interval_hits)) / Decimal(len(interval_hits))
        else:
            coverage = None
    return mae, wape, coverage


def calculate_backtest(
    *,
    invoices: Iterable[InvoiceInput],
    payments: Iterable[PaymentInput],
    promises: Iterable[PromiseInput],
    available_through: date,
) -> BacktestResult:
    """Run a pure chronological synthetic-data backtest without database access."""
    if not isinstance(available_through, date) or isinstance(
        available_through,
        datetime,
    ):
        raise ForecastValidationError("available_through must be a date")

    invoice_list = list(invoices)
    payment_list = list(payments)
    # Promise recording timestamps are unavailable; exclude promises
    # to prevent future-information leakage in historical backtests.

    split = _backtest_split_boundary(invoice_list)
    if split is None:
        return BacktestResult(
            invoice_span_start=None,
            invoice_span_end=None,
            evaluation_boundary=None,
            horizons=(
                BacktestHorizonResult(7, None, None, None, ()),
                BacktestHorizonResult(30, None, None, None, ()),
            ),
        )
    span_start, span_end, evaluation_boundary = split

    horizon_results: list[BacktestHorizonResult] = []
    for horizon_days in (7, 30):
        absolute_errors: list[Decimal] = []
        actuals: list[Decimal] = []
        interval_hits: list[bool] = []
        forecast_origins: list[date] = []

        origin = evaluation_boundary
        while origin <= span_end:
            horizon_end = origin + timedelta(days=horizon_days)
            if horizon_end > available_through:
                break

            forecast = calculate_forecast(
                invoices=invoice_list,
                payments=payment_list,
                promises=(),
                as_of=origin,
                window_days=horizon_days,
            )
            if forecast.availability == "available" and forecast.expected is not None:
                actual = _backtest_actual_cash_capped(
                    invoices=invoice_list,
                    payments=payment_list,
                    origin=origin,
                    horizon_end=horizon_end,
                    eligible_invoice_keys=set(forecast.forecasted_invoice_keys),
                )
                if forecast.expected is not None:
                    absolute_errors.append(abs(forecast.expected - actual))
                    actuals.append(actual)
                    if forecast.low is not None and forecast.high is not None:
                        interval_hits.append(forecast.low <= actual <= forecast.high)
                    forecast_origins.append(origin)

            origin += timedelta(days=30)

        mae, wape, coverage = _backtest_metrics(
            absolute_errors=absolute_errors,
            actuals=actuals,
            interval_hits=interval_hits,
        )
        horizon_results.append(
            BacktestHorizonResult(
                horizon_days=horizon_days,
                mae=mae,
                wape=wape,
                interval_coverage=coverage,
                forecast_origins=tuple(forecast_origins),
            )
        )

    return BacktestResult(
        invoice_span_start=span_start,
        invoice_span_end=span_end,
        evaluation_boundary=evaluation_boundary,
        horizons=tuple(horizon_results),
    )
