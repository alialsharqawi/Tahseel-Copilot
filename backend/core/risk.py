from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

from core.receivables import (
    InvoiceInput,
    PaymentInput,
    calculate_receivables,
)

ZERO = Decimal("0")
ONE = Decimal("1")
POINT = Decimal("1")
TENTH = Decimal("0.1")


@dataclass(frozen=True)
class PromiseInput:
    status: str
    promise_date: date
    resolved_at: datetime | None


@dataclass(frozen=True)
class RiskScoringSettings:
    weights: tuple[int, int, int, int] = (30, 25, 25, 20)
    caps: tuple[int, int, int, int] = (60, 45, 3, 30)
    min_history_invoices: int = 3
    insufficient_history_ratio: Decimal = Decimal("0.4")
    promise_grace_days: int = 2


@dataclass(frozen=True)
class RiskFactor:
    factor: str
    points: int
    detail: str


@dataclass(frozen=True)
class RiskScoreResult:
    score: int
    level: str
    factors: tuple[RiskFactor, ...]


class RiskDateRangeError(ValueError):
    """Raised when a report date falls outside the supported historical window."""


def _year_window_start(report_date: date) -> date:
    if report_date.year <= 1:
        raise RiskDateRangeError(
            "report_date must be in year 2 or later to evaluate a 12-month history window."
        )
    try:
        return report_date.replace(year=report_date.year - 1)
    except ValueError:
        return report_date.replace(year=report_date.year - 1, day=28)


def _decimal_text(value: Decimal) -> str:
    rounded = value.quantize(TENTH, rounding=ROUND_HALF_UP)
    if rounded == rounded.to_integral_value():
        return str(int(rounded))
    return format(rounded, "f")


def _factor_points(raw_points: Decimal, weight: int) -> int:
    return int(
        min(max(raw_points, ZERO), Decimal(weight)).quantize(
            POINT,
            rounding=ROUND_HALF_UP,
        )
    )


def _validate_settings(settings: RiskScoringSettings) -> None:
    if sum(settings.weights) != 100 or any(weight < 0 for weight in settings.weights):
        raise ValueError("Risk weights must be non-negative and total 100.")
    if any(cap <= 0 for cap in settings.caps):
        raise ValueError("Risk caps must be greater than zero.")
    if settings.min_history_invoices < 1:
        raise ValueError("min_history_invoices must be greater than zero.")
    if not ZERO <= settings.insufficient_history_ratio <= ONE:
        raise ValueError("insufficient_history_ratio must be between zero and one.")
    if settings.promise_grace_days < 0:
        raise ValueError("promise_grace_days must not be negative.")


def calculate_risk(
    *,
    invoices: Iterable[InvoiceInput],
    payments: Iterable[PaymentInput],
    promises: Iterable[PromiseInput],
    report_date: date,
    settings: RiskScoringSettings = RiskScoringSettings(),
) -> RiskScoreResult:
    """Calculate one customer's behavior-based risk score for an explicit date."""
    _validate_settings(settings)
    invoice_records = tuple(invoices)
    payment_records = tuple(payments)
    promise_records = tuple(promises)
    history_start = _year_window_start(report_date)
    receivables = calculate_receivables(
        invoices=invoice_records,
        payments=payment_records,
        report_date=report_date,
        period_start=history_start,
        period_end=report_date,
        opening_ar=ZERO,
    )

    overdue_days = max(
        (
            result.days_overdue
            for result in receivables.invoice_results
            if result.balance > ZERO
            and not result.disputed
            and result.days_overdue is not None
        ),
        default=0,
    )
    has_overdue_invoice = any(
        result.balance > ZERO
        and not result.disputed
        and result.days_overdue is not None
        and result.days_overdue > 0
        for result in receivables.invoice_results
    )
    paid_invoices = {
        result.invoice_number: result.final_settlement_date
        for result in receivables.invoice_results
        if result.final_settlement_date is not None
        and history_start <= result.final_settlement_date <= report_date
    }
    invoice_by_number = {invoice.invoice_number: invoice for invoice in invoice_records}
    delays_by_invoice = {
        number: Decimal(
            max(
                (settlement_date - invoice_by_number[number].due_date).days,
                0,
            )
        )
        for number, settlement_date in paid_invoices.items()
    }
    historical_delays = list(delays_by_invoice.values())
    historical_average = (
        sum(historical_delays, ZERO) / Decimal(len(historical_delays))
        if historical_delays
        else ZERO
    )

    recent_start = report_date - timedelta(days=90)
    recent_delays = [
        delays_by_invoice[number]
        for number, settlement_date in paid_invoices.items()
        if settlement_date >= recent_start
    ]

    weights = settings.weights
    caps = settings.caps
    if len(historical_delays) < settings.min_history_invoices:
        historical_points = Decimal(weights[1]) * settings.insufficient_history_ratio
        historical_detail = f"limited history ({len(historical_delays)} paid invoices)"
    else:
        historical_points = Decimal(weights[1]) * min(
            historical_average / Decimal(caps[1]),
            ONE,
        )
        historical_detail = (
            f"historical average delay {_decimal_text(historical_average)} days"
        )

    if not recent_delays and has_overdue_invoice:
        recent_points = Decimal(weights[3])
        recent_detail = "no payments in the last 90 days despite overdue invoices"
    elif not recent_delays:
        recent_points = ZERO
        recent_detail = "no payments in the last 90 days"
    else:
        recent_average = sum(recent_delays, ZERO) / Decimal(len(recent_delays))
        decline = max(recent_average - historical_average, ZERO)
        recent_points = Decimal(weights[3]) * min(
            decline / Decimal(caps[3]),
            ONE,
        )
        recent_detail = (
            f"recent average delay {_decimal_text(recent_average)} days, "
            f"12-month average {_decimal_text(historical_average)} days"
        )

    broken_promise_dates = []
    for promise in promise_records:
        if promise.status not in {"pending", "kept", "broken"}:
            raise ValueError(f"Invalid promise status: {promise.status}")
        if promise.status != "broken" or promise.resolved_at is None:
            continue
        resolved_at = promise.resolved_at
        resolved_date = (
            resolved_at.astimezone(timezone.utc).date()
            if resolved_at.tzinfo is not None
            else resolved_at.date()
        )
        try:
            eligible_date = promise.promise_date + timedelta(
                days=settings.promise_grace_days
            )
        except OverflowError:
            eligible_date = date.max
        if eligible_date <= resolved_date <= report_date:
            broken_promise_dates.append(resolved_date)
    broken_promise_count = sum(
        history_start <= resolved_date <= report_date
        for resolved_date in broken_promise_dates
    )

    raw_factors = (
        (
            "days_overdue",
            Decimal(weights[0]) * min(Decimal(overdue_days) / Decimal(caps[0]), ONE),
            f"oldest overdue invoice is {overdue_days} days overdue"
            if overdue_days
            else "no overdue non-disputed invoices",
        ),
        ("historical_delay", historical_points, historical_detail),
        (
            "broken_promises",
            Decimal(weights[2])
            * min(Decimal(broken_promise_count) / Decimal(caps[2]), ONE),
            f"{broken_promise_count} broken promises in the last 12 months",
        ),
        ("recent_behavior", recent_points, recent_detail),
    )
    factors = tuple(
        RiskFactor(
            factor=name,
            points=_factor_points(points, weight),
            detail=detail,
        )
        for (name, points, detail), weight in zip(
            raw_factors,
            weights,
            strict=True,
        )
    )
    score = sum(factor.points for factor in factors)
    level = (
        "LOW"
        if score <= 30
        else "MEDIUM"
        if score <= 60
        else "HIGH"
        if score <= 80
        else "CRITICAL"
    )
    return RiskScoreResult(score=score, level=level, factors=factors)


__all__ = [
    "PromiseInput",
    "RiskDateRangeError",
    "RiskFactor",
    "RiskScoreResult",
    "RiskScoringSettings",
    "calculate_risk",
]
