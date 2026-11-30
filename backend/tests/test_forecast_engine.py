from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
import core.forecast as forecast_module

from core.forecast import (
    ForecastValidationError,
    PromiseInput,
    _backtest_actual_cash_capped,
    _backtest_metrics,
    _backtest_split_boundary,
    _confidence,
    _payment_probability,
    _promise_keep_probability,
    calculate_backtest,
    calculate_forecast,
    wilson_interval,
)
from core.receivables import InvoiceInput, PaymentInput


def invoice(
    *,
    number: str,
    customer_id: str = "customer-1",
    invoice_date: date = date(2025, 1, 1),
    due_date: date = date(2025, 2, 1),
    amount: Decimal = Decimal("100.00"),
    status: str = "open",
) -> InvoiceInput:
    return InvoiceInput(
        customer_id=customer_id,
        invoice_number=number,
        invoice_date=invoice_date,
        due_date=due_date,
        amount=amount,
        status=status,
    )


def payment(
    *,
    invoice_number: str,
    amount: Decimal,
    customer_id: str = "customer-1",
    payment_date: date,
) -> PaymentInput:
    return PaymentInput(
        customer_id=customer_id,
        invoice_number=invoice_number,
        payment_date=payment_date,
        amount=amount,
    )


def promise(
    *,
    invoice_number: str,
    promise_date: date,
    customer_id: str = "customer-1",
    promised_amount: Decimal = Decimal("20.00"),
    status: str = "pending",
    resolved_at: date | None = None,
) -> PromiseInput:
    return PromiseInput(
        customer_id=customer_id,
        invoice_number=invoice_number,
        promised_amount=promised_amount,
        promise_date=promise_date,
        status=status,
        resolved_at=resolved_at,
    )


def test_wilson_interval_matches_approved_formula() -> None:
    estimate = wilson_interval(5, 10)

    assert estimate.point == Decimal("0.5")
    assert estimate.low == Decimal(
        "0.26925566160142686487542164624761033635046785071888"
    )
    assert estimate.high == Decimal(
        "0.73074433839857313512457835375238966364953214928112"
    )


def test_wilson_interval_matches_zero_and_full_success_extremes() -> None:
    zero = wilson_interval(0, 1)
    full = wilson_interval(1, 1)

    assert zero.low == Decimal("0")
    assert zero.high == Decimal(
        "0.73016911650622972052266242132743303134760288988876"
    )
    assert full.low == Decimal(
        "0.26983088349377027947733757867256696865239711011124"
    )
    assert full.high == Decimal("1")


@pytest.mark.parametrize("successes, outcomes", [(5, 10), (0, 1), (1, 1)])
def test_wilson_interval_accepts_integer_counts(
    successes: int,
    outcomes: int,
) -> None:
    estimate = wilson_interval(successes, outcomes)

    assert isinstance(estimate.successes, int)
    assert isinstance(estimate.outcomes, int)
    assert Decimal("0") <= estimate.low <= estimate.point <= estimate.high <= Decimal("1")


@pytest.mark.parametrize(
    "successes, outcomes",
    [
        (5.0, 10),
        (5, 10.0),
        (True, 10),
        (5, False),
        ("5", 10),
        (5, "10"),
        (None, 10),
        (5, None),
    ],
)
def test_wilson_interval_rejects_non_integer_counts(
    successes: object,
    outcomes: object,
) -> None:
    with pytest.raises(
        ForecastValidationError,
        match="Wilson evidence counts must be integers",
    ):
        wilson_interval(successes, outcomes)


@pytest.mark.parametrize("window_days", [7, 30])
def test_forecast_returns_window_dates(window_days: int) -> None:
    as_of = date(2026, 1, 1)
    result = calculate_forecast(
        invoices=[],
        payments=[],
        promises=[],
        as_of=as_of,
        window_days=window_days,
    )

    assert result.window_start == as_of + timedelta(days=1)
    assert result.window_end == as_of + timedelta(days=window_days)
    assert result.availability == "available"
    assert result.expected == Decimal("0")
    assert result.confidence is None


@pytest.mark.parametrize(
    "window_days",
    [14, 7.0, 30.0, True, False],
)
def test_forecast_rejects_invalid_window(window_days: object) -> None:
    with pytest.raises(ForecastValidationError, match="window_days"):
        calculate_forecast(
            invoices=[],
            payments=[],
            promises=[],
            as_of=date(2026, 1, 1),
            window_days=window_days,
        )


def test_concrete_thirty_day_payment_probability_is_full_success() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIST-30-{index}",
            invoice_date=as_of - timedelta(days=500),
            due_date=as_of - timedelta(days=250 - index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historical_payments = [
        payment(
            invoice_number=historic.invoice_number,
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=30)
            ),
        )
        for historic in historical
    ]

    estimate = _payment_probability(
        target_invoice=target,
        invoices=[target, *historical],
        payments=historical_payments,
        as_of=as_of,
        window_days=30,
        customer_id="customer-1",
    )

    assert estimate is not None
    assert estimate.successes == 5
    assert estimate.outcomes == 5
    assert estimate.point == Decimal("1")
    assert estimate.low == Decimal(
        "0.64884295080797168449362674011568869812906135134522"
    )


@pytest.mark.parametrize(
    ("resolved_count", "supported"),
    [
        (4, False),
        (5, True),
    ],
)
def test_customer_promise_keep_threshold_is_exact(
    resolved_count: int,
    supported: bool,
) -> None:
    as_of = date(2026, 6, 1)
    promises = [
        promise(
            invoice_number=f"P-{index}",
            promise_date=as_of - timedelta(days=30),
            status="kept",
            resolved_at=as_of - timedelta(days=20),
        )
        for index in range(resolved_count)
    ]

    estimate = _promise_keep_probability(
        promises=promises,
        as_of=as_of,
        customer_id="customer-1",
    )
    assert (estimate is not None) is supported


@pytest.mark.parametrize(
    ("historical_count", "supported"),
    [
        (4, False),
        (5, True),
        (19, False),
        (20, True),
    ],
)
def test_payment_history_exact_customer_and_tenant_thresholds(
    historical_count: int,
    supported: bool,
) -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        customer_id="customer-1",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"PAY-HIST-{index}",
            customer_id=(
                "customer-1"
                if historical_count in (4, 5)
                else f"customer-{index + 2}"
            ),
            invoice_date=as_of - timedelta(days=300),
            due_date=as_of - timedelta(days=250 - index),
            amount=Decimal("100.00"),
        )
        for index in range(historical_count)
    ]
    historical_payments = [
        payment(
            invoice_number=historic.invoice_number,
            customer_id=historic.customer_id,
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for historic in historical
    ]
    customer_id = (
        "customer-1"
        if historical_count in (4, 5)
        else None
    )
    minimum = 5 if customer_id is not None else 20

    estimate = _payment_probability(
        target_invoice=target,
        invoices=[target, *historical],
        payments=historical_payments,
        as_of=as_of,
        window_days=7,
        customer_id=customer_id,
    )
    assert (estimate is not None) is supported
    if estimate is not None:
        assert estimate.outcomes >= minimum


def test_promise_keep_tenant_threshold_requires_twenty_resolved_promises() -> None:
    as_of = date(2026, 6, 1)
    nineteen = [
        promise(
            invoice_number=f"P-{index}",
            promise_date=as_of - timedelta(days=30),
            status="kept",
            resolved_at=as_of - timedelta(days=20),
        )
        for index in range(19)
    ]
    twenty = [
        *nineteen,
        promise(
            invoice_number="P-19",
            promise_date=as_of - timedelta(days=30),
            status="kept",
            resolved_at=as_of - timedelta(days=20),
        ),
    ]

    assert _promise_keep_probability(
        promises=nineteen,
        as_of=as_of,
        customer_id=None,
    ) is None
    assert _promise_keep_probability(
        promises=twenty,
        as_of=as_of,
        customer_id=None,
    ) is not None


def test_resolved_promise_exactly_at_365_day_boundary_is_eligible() -> None:
    as_of = date(2026, 6, 1)
    promises = [
        promise(
            invoice_number=f"P-{index}",
            promise_date=as_of - timedelta(days=400),
            status="kept",
            resolved_at=(
                as_of - timedelta(days=365)
                if index == 0
                else as_of - timedelta(days=300)
            ),
        )
        for index in range(5)
    ]

    estimate = _promise_keep_probability(
        promises=promises,
        as_of=as_of,
        customer_id="customer-1",
    )

    assert promises[0].resolved_at == as_of - timedelta(days=365)
    assert estimate is not None
    assert estimate.outcomes == 5


def test_resolved_promise_outside_365_day_boundary_is_excluded() -> None:
    as_of = date(2026, 6, 1)
    promises = [
        promise(
            invoice_number=f"P-{index}",
            promise_date=as_of - timedelta(days=400),
            status="kept",
            resolved_at=(
                as_of - timedelta(days=366)
                if index == 0
                else as_of - timedelta(days=300)
            ),
        )
        for index in range(5)
    ]

    estimate = _promise_keep_probability(
        promises=promises,
        as_of=as_of,
        customer_id="customer-1",
    )

    assert promises[0].resolved_at == as_of - timedelta(days=366)
    assert estimate is None


@pytest.mark.parametrize(
    ("evidence_count", "width", "expected"),
    [
        (9, Decimal("0.50"), "low"),
        (9, Decimal("0.50") + Decimal("0.0001"), "low"),
        (10, Decimal("0.50"), "medium"),
        (29, Decimal("0.25"), "medium"),
        (29, Decimal("0.25") + Decimal("0.0001"), "medium"),
        (30, Decimal("0.25"), "high"),
        (30, Decimal("0.25") + Decimal("0.0001"), "medium"),
    ],
)
def test_confidence_exact_thresholds(
    evidence_count: int,
    width: Decimal,
    expected: str,
) -> None:
    if width == Decimal("0.50"):
        low = Decimal("0")
        high = Decimal("0.50")
    elif width > Decimal("0.50"):
        low = Decimal("0")
        high = Decimal("0.5001")
    elif width == Decimal("0.25"):
        low = Decimal("0")
        high = Decimal("0.25")
    else:
        low = Decimal("0")
        high = Decimal("0.2501")

    confidence = _confidence(
        evidence_count=evidence_count,
        low=low,
        high=high,
        non_disputed_open_balance=Decimal("1"),
    )
    assert confidence == expected


def test_insufficient_history_returns_unavailable() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )

    result = calculate_forecast(
        invoices=[target],
        payments=[],
        promises=[],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "unavailable"
    assert result.low is None
    assert result.expected is None
    assert result.high is None
    assert result.confidence is None
    assert result.unavailable_reason == "insufficient_history"


def test_customer_history_is_supported_at_five_outcomes() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = []
    historical_payments = []
    for index in range(5):
        historic = invoice(
            number=f"HIST-{index}",
            customer_id="customer-1",
            invoice_date=as_of - timedelta(days=300),
            due_date=as_of - timedelta(days=250 - index),
            amount=Decimal("100.00"),
        )
        historical.append(historic)
        aligned = historic.due_date + (as_of - target.due_date)
        historical_payments.append(
            payment(
                invoice_number=historic.invoice_number,
                amount=Decimal("100.00"),
                payment_date=aligned + timedelta(days=5),
            )
        )

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected is not None
    assert Decimal("0") <= result.low <= result.expected <= result.high
    assert result.confidence == "low"


def test_tenant_history_fallback_requires_twenty_outcomes() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        customer_id="customer-1",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"TENANT-HIST-{index}",
            customer_id=f"customer-{index + 2}",
            invoice_date=as_of - timedelta(days=300),
            due_date=as_of - timedelta(days=250 - (index % 20)),
            amount=Decimal("100.00"),
        )
        for index in range(20)
    ]
    historical_payments = [
        payment(
            invoice_number=f"TENANT-HIST-{index}",
            customer_id=f"customer-{index + 2}",
            amount=Decimal("100.00"),
            payment_date=(historic.due_date + (as_of - target.due_date) + timedelta(days=5)),
        )
        for index, historic in enumerate(historical)
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("100.00")
    assert result.confidence == "medium"


def test_thirty_outcomes_can_return_high_confidence() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        customer_id="customer-1",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIGH-HIST-{index}",
            customer_id="customer-1",
            invoice_date=as_of - timedelta(days=300),
            due_date=as_of - timedelta(days=250 - index),
            amount=Decimal("100.00"),
        )
        for index in range(30)
    ]
    historical_payments = [
        payment(
            invoice_number=f"HIGH-HIST-{index}",
            customer_id="customer-1",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("100.00")
    assert result.confidence == "high"


def test_disputed_balance_is_excluded() -> None:
    as_of = date(2026, 6, 1)
    disputed = invoice(
        number="DISPUTED",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("40.00"),
        status="disputed",
    )

    result = calculate_forecast(
        invoices=[disputed],
        payments=[],
        promises=[],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.low == Decimal("0")
    assert result.expected == Decimal("0")
    assert result.high == Decimal("0")
    assert result.confidence is None
    assert result.excluded_disputed_amount == Decimal("40.00")


def test_partial_payment_reduces_forecast_balance() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2025, 1, 1),
            due_date=date(2025, 8, 1) + timedelta(days=index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historic_payments = [
        payment(
            invoice_number=f"HIST-{index}",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
    ]
    payments_in = [
        payment(
            invoice_number="TARGET",
            amount=Decimal("25.00"),
            payment_date=date(2026, 5, 20),
        ),
        *historic_payments,
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=payments_in,
        promises=[],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("75.00")
    assert result.low <= result.expected <= result.high


def test_future_records_are_ignored_before_validation() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    future = invoice(
        number="FUTURE",
        invoice_date=date(2026, 7, 1),
        due_date=date(2026, 7, 15),
        amount=Decimal("-10.00"),
        status="not-a-status",
    )

    result = calculate_forecast(
        invoices=[target, future],
        payments=[
            payment(
                invoice_number="FUTURE",
                amount=Decimal("-5.00"),
                payment_date=date(2026, 7, 2),
            )
        ],
        promises=[],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "unavailable"
    assert result.unavailable_reason == "insufficient_history"
    assert result.excluded_disputed_amount == Decimal("0")


def test_historical_invoice_issued_after_aligned_date_is_ineligible() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historic = invoice(
        number="HIST",
        customer_id="customer-1",
        invoice_date=date(2026, 1, 20),
        due_date=date(2026, 1, 1),
        amount=Decimal("100.00"),
    )
    elapsed = as_of - target.due_date
    aligned_date = historic.due_date + elapsed

    estimate = _payment_probability(
        target_invoice=target,
        invoices=[target, historic],
        payments=[],
        as_of=as_of,
        window_days=7,
        customer_id="customer-1",
    )

    assert historic.invoice_date > aligned_date
    assert estimate is None


def test_historical_invoice_full_window_must_have_elapsed_by_as_of() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historic = invoice(
        number="HIST",
        invoice_date=date(2025, 1, 1),
        due_date=as_of - timedelta(days=1),
        amount=Decimal("100.00"),
    )

    estimate = _payment_probability(
        target_invoice=target,
        invoices=[target, historic],
        payments=[],
        as_of=as_of,
        window_days=30,
        customer_id="customer-1",
    )

    assert estimate is None


def test_historical_settlement_before_aligned_date_makes_outcome_ineligible() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=as_of - timedelta(days=500),
            due_date=as_of - timedelta(days=250 - index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    payments = []
    for index, historic in enumerate(historical):
        aligned = historic.due_date + (as_of - target.due_date)
        payments.append(
            payment(
                invoice_number=historic.invoice_number,
                amount=Decimal("100.00"),
                payment_date=(
                    aligned - timedelta(days=1)
                    if index == 0
                    else aligned + timedelta(days=5)
                ),
            )
        )

    estimate = _payment_probability(
        target_invoice=target,
        invoices=[target, *historical],
        payments=payments,
        as_of=as_of,
        window_days=7,
        customer_id="customer-1",
    )

    assert estimate is None


def test_historical_settlement_after_forecast_window_is_failure() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=as_of - timedelta(days=500),
            due_date=as_of - timedelta(days=250 - index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    payments = [
        payment(
            invoice_number=historic.invoice_number,
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=8)
            ),
        )
        for historic in historical
    ]

    estimate = _payment_probability(
        target_invoice=target,
        invoices=[target, *historical],
        payments=payments,
        as_of=as_of,
        window_days=7,
        customer_id="customer-1",
    )

    assert estimate is not None
    assert estimate.successes == 0
    assert estimate.outcomes == 5
    assert estimate.point == Decimal("0")


def test_historical_due_date_exactly_at_365_day_boundary_is_eligible() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historic = invoice(
        number="HIST",
        invoice_date=as_of - timedelta(days=500),
        due_date=as_of - timedelta(days=365),
        amount=Decimal("100.00"),
    )
    aligned = historic.due_date + (as_of - target.due_date)

    estimate = _payment_probability(
        target_invoice=target,
        invoices=[
            target,
            historic,
            *[
                invoice(
                    number=f"HIST-{index}",
                    invoice_date=as_of - timedelta(days=500),
                    due_date=as_of - timedelta(days=300 + index),
                    amount=Decimal("100.00"),
                )
                for index in range(4)
            ],
        ],
        payments=[
            payment(
                invoice_number=historic.invoice_number,
                amount=Decimal("100.00"),
                payment_date=aligned + timedelta(days=5),
            ),
            *[
                payment(
                    invoice_number=f"HIST-{index}",
                    amount=Decimal("100.00"),
                    payment_date=(
                        (as_of - timedelta(days=300 + index))
                        + (as_of - target.due_date)
                        + timedelta(days=5)
                    ),
                )
                for index in range(4)
            ],
        ],
        as_of=as_of,
        window_days=7,
        customer_id="customer-1",
    )

    assert historic.due_date == as_of - timedelta(days=365)
    assert estimate is not None
    assert estimate.outcomes == 5


def test_historical_due_date_just_outside_365_day_boundary_is_excluded() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=as_of - timedelta(days=500),
            due_date=(
                as_of - timedelta(days=365)
                if index == 0
                else as_of - timedelta(days=300 + index)
            ),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historical[0] = invoice(
        number="OUTSIDE",
        invoice_date=as_of - timedelta(days=500),
        due_date=as_of - timedelta(days=366),
        amount=Decimal("100.00"),
    )
    historical_payments = [
        payment(
            invoice_number=historic.invoice_number,
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for historic in historical
    ]

    estimate = _payment_probability(
        target_invoice=target,
        invoices=[target, *historical],
        payments=historical_payments,
        as_of=as_of,
        window_days=7,
        customer_id="customer-1",
    )

    assert historical[0].due_date == as_of - timedelta(days=366)
    assert estimate is None


def test_overpayment_does_not_offset_another_invoice() -> None:
    as_of = date(2026, 6, 1)
    overpaid = invoice(
        number="OVERPAID",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("80.00"),
    )
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("50.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2025, 1, 1),
            due_date=date(2025, 8, 1) + timedelta(days=index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    payments_in = [
        payment(
            invoice_number="OVERPAID",
            amount=Decimal("100.00"),
            payment_date=date(2026, 5, 20),
        ),
    ]
    for index, historic in enumerate(historical):
        payments_in.append(
            payment(
                invoice_number=f"HIST-{index}",
                amount=Decimal("100.00"),
                payment_date=(
                    historic.due_date
                    + (as_of - target.due_date)
                    + timedelta(days=5)
                ),
            )
        )

    result = calculate_forecast(
        invoices=[overpaid, target, *historical],
        payments=payments_in,
        promises=[],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("50.00")


def test_promise_inside_window_never_increases_invoice_balance() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2025, 1, 1),
            due_date=date(2025, 8, 1) + timedelta(days=index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historical_payments = [
        payment(
            invoice_number=f"HIST-{index}",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[
            promise(
                invoice_number="TARGET",
                promise_date=as_of + timedelta(days=3),
                promised_amount=Decimal("150.00"),
            )
        ],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("100.00")
    assert result.low <= result.expected <= result.high


def test_supported_broken_and_kept_promise_history_weights_tranche() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2025, 1, 1),
            due_date=date(2025, 8, 1) + timedelta(days=index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historical_payments = [
        payment(
            invoice_number=f"HIST-{index}",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
    ]
    resolved_promises = [
        promise(
            invoice_number=f"HIST-{index}",
            promise_date=as_of - timedelta(days=30),
            promised_amount=Decimal("100.00"),
            status="kept" if index < 3 else "broken",
            resolved_at=as_of - timedelta(days=20),
        )
        for index in range(5)
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[
            *resolved_promises,
            promise(
                invoice_number="TARGET",
                promise_date=as_of + timedelta(days=3),
                promised_amount=Decimal("100.00"),
            ),
        ],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("60.00")
    assert result.low <= result.expected <= result.high


def test_promise_keep_history_unavailable_falls_back_to_invoice_probability() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2025, 1, 1),
            due_date=date(2025, 8, 1) + timedelta(days=index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historical_payments = [
        payment(
            invoice_number=f"HIST-{index}",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[
            promise(
                invoice_number="TARGET",
                promise_date=as_of + timedelta(days=3),
                promised_amount=Decimal("100.00"),
            )
        ],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("100.00")
    assert result.low == Decimal(
        "64.884295080797168449362674011568869812906135134522"
    )
    assert result.high == Decimal("100.00")


def test_after_window_promise_contributes_zero() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("70.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2025, 1, 1),
            due_date=date(2025, 8, 1) + timedelta(days=index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historical_payments = [
        payment(
            invoice_number=f"HIST-{index}",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
    ]
    resolved_promises = [
        promise(
            invoice_number=f"P-{index}",
            promise_date=as_of - timedelta(days=30),
            status="kept" if index < 3 else "broken",
            resolved_at=as_of - timedelta(days=20),
        )
        for index in range(5)
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[
            *resolved_promises,
            promise(
                invoice_number="TARGET",
                promise_date=as_of + timedelta(days=4),
                promised_amount=Decimal("40.00"),
            ),
            promise(
                invoice_number="TARGET",
                promise_date=as_of + timedelta(days=8),
                promised_amount=Decimal("100.00"),
            ),
        ],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("54.00")
    assert result.low == Decimal(
        "30.363768122235711831605276229163762422807574494897"
    )
    assert result.high == Decimal(
        "64.292264008467212179152539895232408106096756856221"
    )


def test_mixed_invoice_and_promise_components_have_exact_range() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )
    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2025, 1, 1),
            due_date=date(2025, 8, 1) + timedelta(days=index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historical_payments = [
        payment(
            invoice_number=f"HIST-{index}",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
    ]
    resolved_promises = [
        promise(
            invoice_number=f"P-{index}",
            promise_date=as_of - timedelta(days=30),
            status="kept" if index < 3 else "broken",
            resolved_at=as_of - timedelta(days=20),
        )
        for index in range(5)
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[
            *resolved_promises,
            promise(
                invoice_number="TARGET",
                promise_date=as_of + timedelta(days=3),
                promised_amount=Decimal("50.00"),
            ),
        ],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("80.00")
    assert result.confidence == "low"
    assert result.low == Decimal(
        "46.065247037894285845676929537900811755122735010437"
    )
    assert result.high == Decimal(
        "92.865330010584015223940674869040510132620946070276"
    )


def test_promise_after_window_contributes_zero() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )

    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2025, 1, 1),
            due_date=date(2025, 8, 1) + timedelta(days=index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historical_payments = [
        payment(
            invoice_number=f"HIST-{index}",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
    ]
    resolved_promises = [
        promise(
            invoice_number=f"P-{index}",
            promise_date=as_of - timedelta(days=30),
            status="kept" if index < 3 else "broken",
            resolved_at=as_of - timedelta(days=20),
        )
        for index in range(5)
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[
            *resolved_promises,
            promise(
                invoice_number="TARGET",
                promise_date=as_of + timedelta(days=8),
                promised_amount=Decimal("100.00"),
            )
        ],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("100.00")
    assert result.low == Decimal(
        "64.884295080797168449362674011568869812906135134522"
    )
    assert result.high == Decimal("100")
    assert result.confidence == "low"


def test_stale_pending_promise_is_ignored() -> None:
    as_of = date(2026, 6, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=Decimal("100.00"),
    )

    historical = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2025, 1, 1),
            due_date=date(2025, 8, 1) + timedelta(days=index),
            amount=Decimal("100.00"),
        )
        for index in range(5)
    ]
    historical_payments = [
        payment(
            invoice_number=f"HIST-{index}",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[
            promise(
                invoice_number="TARGET",
                promise_date=as_of,
                promised_amount=Decimal("100.00"),
            )
        ],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert result.expected == Decimal("100.00")


def test_probability_weighted_totals_retain_more_than_28_significant_digits() -> None:
    as_of = date(2026, 6, 1)
    balance = Decimal("1234567890123456789012345.67")
    target = invoice(
        number="TARGET",
        invoice_date=date(2026, 5, 1),
        due_date=date(2026, 5, 15),
        amount=balance,
    )
    historical = [
        invoice(
            number=f"PRECISION-HIST-{index}",
            customer_id="customer-1",
            invoice_date=as_of - timedelta(days=300),
            due_date=as_of - timedelta(days=250 - index),
            amount=Decimal("100.00"),
            status="disputed" if index == 0 else "open",
        )
        for index in range(30)
    ]
    historical_payments = [
        payment(
            invoice_number=f"PRECISION-HIST-{index}",
            customer_id="customer-1",
            amount=Decimal("100.00"),
            payment_date=(
                historic.due_date
                + (as_of - target.due_date)
                + timedelta(days=5)
            ),
        )
        for index, historic in enumerate(historical)
        if index > 0
    ]

    result = calculate_forecast(
        invoices=[target, *historical],
        payments=historical_payments,
        promises=[],
        as_of=as_of,
        window_days=7,
    )

    assert result.availability == "available"
    assert len(result.expected.as_tuple().digits) > 28


def test_backtest_split_uses_70_percent_of_invoice_date_span() -> None:
    invoices = [
        invoice(number="FIRST", invoice_date=date(2026, 1, 1)),
        invoice(number="LAST", invoice_date=date(2026, 5, 31)),
    ]

    split = _backtest_split_boundary(invoices)

    assert split is not None
    span_start, span_end, boundary = split
    assert span_start == date(2026, 1, 1)
    assert span_end == date(2026, 5, 31)
    assert boundary == date(2026, 4, 16)


def test_backtest_metrics_are_exact() -> None:
    mae, wape, coverage = _backtest_metrics(
        absolute_errors=[Decimal("10"), Decimal("30")],
        actuals=[Decimal("40"), Decimal("60")],
        interval_hits=[True, False],
    )

    assert mae == Decimal("20")
    assert wape == Decimal("0.4")
    assert coverage == Decimal("0.5")


def test_backtest_wape_is_null_when_actual_total_is_zero() -> None:
    mae, wape, coverage = _backtest_metrics(
        absolute_errors=[Decimal("10")],
        actuals=[Decimal("0")],
        interval_hits=[True],
    )

    assert mae == Decimal("10")
    assert wape is None
    assert coverage == Decimal("1")


def test_backtest_actual_cash_caps_per_invoice_and_excludes_disputed() -> None:
    as_of = date(2026, 1, 1)
    open_invoice = invoice(
        number="OPEN",
        invoice_date=date(2025, 12, 1),
        due_date=date(2026, 1, 1),
        amount=Decimal("60"),
    )
    disputed_invoice = invoice(
        number="DISPUTED",
        invoice_date=date(2025, 12, 1),
        due_date=date(2026, 1, 1),
        amount=Decimal("100"),
        status="disputed",
    )
    payments = [
        payment(
            invoice_number="OPEN",
            amount=Decimal("80"),
            payment_date=date(2026, 1, 5),
        ),
        payment(
            invoice_number="DISPUTED",
            amount=Decimal("100"),
            payment_date=date(2026, 1, 6),
        ),
        payment(
            invoice_number="OPEN",
            amount=Decimal("999"),
            payment_date=date(2026, 1, 20),
        ),
    ]

    actual = _backtest_actual_cash_capped(
        invoices=[open_invoice, disputed_invoice],
        payments=payments,
        origin=as_of,
        horizon_end=date(2026, 1, 8),
    )

    assert actual == Decimal("60")


def test_backtest_actual_cash_ignores_payments_after_horizon_end() -> None:
    origin = date(2026, 1, 1)
    target = invoice(
        number="TARGET",
        invoice_date=date(2025, 12, 1),
        due_date=date(2026, 1, 1),
        amount=Decimal("100"),
    )
    payments = [
        payment(
            invoice_number="TARGET",
            amount=Decimal("30"),
            payment_date=date(2026, 1, 5),
        ),
        payment(
            invoice_number="TARGET",
            amount=Decimal("70"),
            payment_date=date(2026, 1, 20),
        ),
    ]

    actual = _backtest_actual_cash_capped(
        invoices=[target],
        payments=payments,
        origin=origin,
        horizon_end=date(2026, 1, 8),
    )

    assert actual == Decimal("30")


def test_backtest_incomplete_horizons_return_no_origins() -> None:
    invoices = [
        invoice(number="FIRST", invoice_date=date(2026, 1, 1)),
        invoice(number="LAST", invoice_date=date(2026, 5, 31)),
    ]

    result = calculate_backtest(
        invoices=invoices,
        payments=[],
        promises=[],
        available_through=date(2026, 2, 1),
    )

    assert result.invoice_span_start == date(2026, 1, 1)
    assert result.invoice_span_end == date(2026, 5, 31)
    assert result.evaluation_boundary == date(2026, 4, 16)
    assert result.horizons[0].forecast_origins == ()
    assert result.horizons[1].forecast_origins == ()
    assert result.horizons[0].mae is None
    assert result.horizons[1].mae is None


def test_backtest_empty_input_has_no_split_or_origins() -> None:
    result = calculate_backtest(
        invoices=[],
        payments=[],
        promises=[],
        available_through=date(2026, 5, 31),
    )

    assert result.invoice_span_start is None
    assert result.invoice_span_end is None
    assert result.evaluation_boundary is None
    assert all(horizon.mae is None for horizon in result.horizons)
    assert all(horizon.forecast_origins == () for horizon in result.horizons)


def test_backtest_requires_explicit_available_through() -> None:
    with pytest.raises(TypeError):
        calculate_backtest(
            invoices=[],
            payments=[],
            promises=[],
        )


@pytest.mark.parametrize(
    "available_through",
    [datetime(2026, 5, 31), "2026-05-31", 0, True],
)
def test_backtest_rejects_invalid_available_through(
    available_through: object,
) -> None:
    with pytest.raises(
        ForecastValidationError,
        match="available_through must be a date",
    ):
        calculate_backtest(
            invoices=[],
            payments=[],
            promises=[],
            available_through=available_through,
        )


def test_backtest_origins_start_at_boundary_then_every_30_days(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_calculate_forecast = forecast_module.calculate_forecast
    received_promises: list[tuple[PromiseInput, ...]] = []

    def recording_calculate_forecast(**kwargs: Any) -> Any:
        received_promises.append(tuple(kwargs["promises"]))
        return original_calculate_forecast(**kwargs)

    monkeypatch.setattr(
        forecast_module,
        "calculate_forecast",
        recording_calculate_forecast,
    )

    invoices = [
        invoice(
            number=f"HIST-{index}",
            invoice_date=date(2026, 1, 1) + timedelta(days=index),
            due_date=date(2026, 1, 31),
            amount=Decimal("100"),
            status="paid",
        )
        for index in range(30)
    ]
    invoices.append(
        invoice(
            number="TARGET",
            invoice_date=date(2026, 6, 30),
            due_date=date(2026, 7, 30),
            amount=Decimal("100"),
        )
    )
    invoices.append(
        invoice(
            number="TARGET-AT-BOUNDARY",
            invoice_date=date(2026, 4, 1),
            due_date=date(2026, 5, 31),
            amount=Decimal("100"),
        )
    )

    result = calculate_backtest(
        invoices=invoices,
        payments=[
            payment(
                invoice_number=f"HIST-{index}",
                amount=Decimal("100"),
                payment_date=date(2026, 2, 5),
            )
            for index in range(30)
        ],
        promises=[
            promise(
                invoice_number="TARGET",
                promise_date=date(2026, 7, 2),
                promised_amount=Decimal("100"),
            )
        ],
        available_through=date(2026, 8, 1),
    )

    assert received_promises
    assert all(not items for items in received_promises)
    assert result.evaluation_boundary is not None
    assert result.horizons[0].forecast_origins
    assert result.horizons[0].forecast_origins[0] == result.evaluation_boundary
    for previous, current in zip(
        result.horizons[0].forecast_origins,
        result.horizons[0].forecast_origins[1:],
        strict=False,
    ):
        assert current == previous + timedelta(days=30)
