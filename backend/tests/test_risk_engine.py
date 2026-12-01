from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from core.receivables import InvoiceInput, PaymentInput
from core.risk import (
    PromiseInput,
    RiskScoringSettings,
    calculate_risk,
)

REPORT_DATE = date(2026, 11, 30)


def invoice(
    number: str,
    *,
    due_date: date,
    amount: Decimal = Decimal("100"),
    status: str = "open",
) -> InvoiceInput:
    return InvoiceInput(
        customer_id="customer-1",
        invoice_number=number,
        invoice_date=due_date - timedelta(days=30),
        due_date=due_date,
        amount=amount,
        status=status,  # type: ignore[arg-type]
    )


def payment(
    number: str,
    *,
    paid_date: date,
    amount: Decimal = Decimal("100"),
) -> PaymentInput:
    return PaymentInput(
        customer_id="customer-1",
        invoice_number=number,
        payment_date=paid_date,
        amount=amount,
    )


def score(
    invoices: list[InvoiceInput],
    payments: list[PaymentInput] | None = None,
    promises: list[PromiseInput] | None = None,
    *,
    report_date: date = REPORT_DATE,
    settings: RiskScoringSettings = RiskScoringSettings(),
):
    return calculate_risk(
        invoices=invoices,
        payments=payments or [],
        promises=promises or [],
        report_date=report_date,
        settings=settings,
    )


def points(result, factor: str) -> int:
    return next(item.points for item in result.factors if item.factor == factor)


def test_score_matches_prd_abc_example_and_factor_points_sum() -> None:
    recent_settlement = REPORT_DATE - timedelta(days=15)
    invoices = [
        invoice("OVERDUE", due_date=REPORT_DATE - timedelta(days=52)),
        invoice("RECENT", due_date=recent_settlement - timedelta(days=45)),
        invoice(
            "HISTORY-1",
            due_date=REPORT_DATE - timedelta(days=153),
        ),
        invoice(
            "HISTORY-2",
            due_date=REPORT_DATE - timedelta(days=178),
        ),
    ]
    payments = [
        payment("RECENT", paid_date=recent_settlement),
        payment("HISTORY-1", paid_date=REPORT_DATE - timedelta(days=128)),
        payment("HISTORY-2", paid_date=REPORT_DATE - timedelta(days=152)),
    ]
    promises = [
        PromiseInput(
            status="broken",
            promise_date=REPORT_DATE - timedelta(days=50 + index),
            resolved_at=datetime.combine(
                REPORT_DATE - timedelta(days=48 + index),
                datetime.min.time(),
                tzinfo=timezone.utc,
            ),
        )
        for index in range(2)
    ]

    result = score(invoices, payments, promises)

    assert [factor.points for factor in result.factors] == [26, 18, 17, 9]
    assert result.score == 70
    assert result.level == "HIGH"
    assert sum(factor.points for factor in result.factors) == result.score


def test_historical_insufficient_history_does_not_suppress_recent_behavior() -> None:
    older_settlement = REPORT_DATE - timedelta(days=120)
    recent_settlement = REPORT_DATE - timedelta(days=10)
    result = score(
        [
            invoice("ON-TIME", due_date=older_settlement),
            invoice("LATE", due_date=recent_settlement - timedelta(days=60)),
        ],
        [
            payment("ON-TIME", paid_date=older_settlement),
            payment("LATE", paid_date=recent_settlement),
        ],
    )

    assert points(result, "historical_delay") == 10
    assert points(result, "recent_behavior") == 20
    assert "limited history" in next(
        factor.detail
        for factor in result.factors
        if factor.factor == "historical_delay"
    )


def test_no_recent_payments_with_overdue_invoices_awards_full_recent_weight() -> None:
    result = score([invoice("OVERDUE", due_date=REPORT_DATE - timedelta(days=30))])

    assert points(result, "recent_behavior") == 20
    assert "despite overdue invoices" in next(
        factor.detail for factor in result.factors if factor.factor == "recent_behavior"
    )


def test_no_recent_payments_without_overdue_invoices_awards_no_recent_points() -> None:
    result = score([invoice("CURRENT", due_date=REPORT_DATE)])

    assert points(result, "recent_behavior") == 0


def test_disputed_overdue_invoice_does_not_change_days_factor_but_triggers_recent_rule() -> (
    None
):
    result = score(
        [
            invoice(
                "DISPUTED",
                due_date=REPORT_DATE - timedelta(days=30),
                status="disputed",
            )
        ]
    )

    assert points(result, "days_overdue") == 0
    assert points(result, "recent_behavior") == 20


def test_each_factor_is_capped_and_debt_amount_does_not_change_risk() -> None:
    settings = RiskScoringSettings(
        min_history_invoices=1,
        insufficient_history_ratio=Decimal("0.4"),
    )
    smaller = score(
        [invoice("OVERDUE", due_date=REPORT_DATE - timedelta(days=120))],
        settings=settings,
    )
    larger = score(
        [
            invoice(
                "OVERDUE",
                due_date=REPORT_DATE - timedelta(days=120),
                amount=Decimal("1000000"),
            )
        ],
        settings=settings,
    )

    assert smaller == larger
    assert 0 <= smaller.score <= 100
    assert all(
        0 <= factor.points <= weight
        for factor, weight in zip(
            smaller.factors,
            settings.weights,
            strict=True,
        )
    )


def test_exact_half_point_uses_round_half_up() -> None:
    settings = RiskScoringSettings(
        weights=(1, 99, 0, 0),
        caps=(2, 45, 3, 30),
        min_history_invoices=1,
    )
    result = score(
        [
            invoice("OVERDUE", due_date=REPORT_DATE - timedelta(days=1)),
            invoice(
                "PAID",
                due_date=REPORT_DATE - timedelta(days=10),
            ),
        ],
        [payment("PAID", paid_date=REPORT_DATE - timedelta(days=9))],
        settings=settings,
    )

    assert points(result, "days_overdue") == 1


def test_broken_promise_window_uses_resolved_at_not_grace_date() -> None:
    cutoff = REPORT_DATE.replace(year=REPORT_DATE.year - 1)
    resolved_inside = PromiseInput(
        status="broken",
        promise_date=REPORT_DATE - timedelta(days=10),
        resolved_at=datetime.combine(
            REPORT_DATE - timedelta(days=1),
            datetime.min.time(),
            tzinfo=timezone.utc,
        ),
    )
    grace_date_before_cutoff = PromiseInput(
        status="broken",
        promise_date=cutoff - timedelta(days=10),
        resolved_at=datetime.combine(
            cutoff,
            datetime.min.time(),
            tzinfo=timezone.utc,
        ),
    )

    result = score([], promises=[resolved_inside, grace_date_before_cutoff])

    assert points(result, "broken_promises") == 17


def test_broken_promise_before_grace_date_is_not_counted() -> None:
    promise = PromiseInput(
        status="broken",
        promise_date=REPORT_DATE - timedelta(days=3),
        resolved_at=datetime.combine(
            REPORT_DATE - timedelta(days=2),
            datetime.min.time(),
            tzinfo=timezone.utc,
        ),
    )

    result = score([], promises=[promise])

    assert points(result, "broken_promises") == 0


def test_broken_promise_on_grace_date_is_counted() -> None:
    promise = PromiseInput(
        status="broken",
        promise_date=REPORT_DATE - timedelta(days=2),
        resolved_at=datetime.combine(
            REPORT_DATE,
            datetime.min.time(),
            tzinfo=timezone.utc,
        ),
    )

    result = score([], promises=[promise])

    assert points(result, "broken_promises") == 8


@pytest.mark.parametrize("status", ["pending", "kept"])
def test_pending_and_kept_promises_are_not_counted(status: str) -> None:
    promise = PromiseInput(
        status=status,
        promise_date=REPORT_DATE - timedelta(days=10),
        resolved_at=datetime.combine(
            REPORT_DATE - timedelta(days=8),
            datetime.min.time(),
            tzinfo=timezone.utc,
        ),
    )

    result = score([], promises=[promise])

    assert points(result, "broken_promises") == 0


def test_broken_promise_without_resolved_at_is_not_counted() -> None:
    promise = PromiseInput(
        status="broken",
        promise_date=REPORT_DATE - timedelta(days=10),
        resolved_at=None,
    )

    result = score([], promises=[promise])

    assert points(result, "broken_promises") == 0


def test_history_uses_exact_final_settlement_date_and_same_day_aggregation() -> None:
    due_date = REPORT_DATE - timedelta(days=100)
    settlement_date = REPORT_DATE - timedelta(days=20)
    result = score(
        [invoice("SETTLED", due_date=due_date)],
        [
            payment("SETTLED", paid_date=settlement_date, amount=Decimal("40")),
            payment("SETTLED", paid_date=settlement_date, amount=Decimal("60")),
            payment(
                "SETTLED",
                paid_date=settlement_date + timedelta(days=1),
                amount=Decimal("50"),
            ),
        ],
        settings=RiskScoringSettings(min_history_invoices=1),
    )

    assert points(result, "historical_delay") == 25
    assert "average delay 80 days" in next(
        factor.detail
        for factor in result.factors
        if factor.factor == "historical_delay"
    )


def test_historical_delay_window_includes_exact_twelve_month_cutoff_only() -> None:
    cutoff_date = REPORT_DATE.replace(year=REPORT_DATE.year - 1)
    settlement_before_cutoff = cutoff_date - timedelta(days=1)
    result = score(
        [
            invoice("AT-CUTOFF", due_date=cutoff_date - timedelta(days=10)),
            invoice(
                "BEFORE-CUTOFF",
                due_date=settlement_before_cutoff - timedelta(days=20),
            ),
        ],
        [
            payment("AT-CUTOFF", paid_date=cutoff_date),
            payment("BEFORE-CUTOFF", paid_date=settlement_before_cutoff),
        ],
        settings=RiskScoringSettings(min_history_invoices=1),
    )

    assert points(result, "historical_delay") == 6
    assert "average delay 10 days" in next(
        factor.detail
        for factor in result.factors
        if factor.factor == "historical_delay"
    )


def test_partial_payment_is_not_eligible_for_historical_delay() -> None:
    result = score(
        [invoice("PARTIAL", due_date=REPORT_DATE - timedelta(days=100))],
        [
            payment(
                "PARTIAL",
                paid_date=REPORT_DATE - timedelta(days=20),
                amount=Decimal("50"),
            ),
            payment(
                "PARTIAL",
                paid_date=REPORT_DATE - timedelta(days=10),
                amount=Decimal("49"),
            ),
        ],
    )

    assert points(result, "historical_delay") == 10
    assert "limited history (0 paid invoices)" in next(
        factor.detail
        for factor in result.factors
        if factor.factor == "historical_delay"
    )


@pytest.mark.parametrize(
    ("settlement_age_days", "expected_points"),
    [
        (91, 0),
        (90, 10),
    ],
)
def test_recent_payment_window_is_inclusive_at_ninety_day_cutoff(
    settlement_age_days: int,
    expected_points: int,
) -> None:
    settlement_date = REPORT_DATE - timedelta(days=settlement_age_days)
    older_settlement = REPORT_DATE - timedelta(days=120)
    result = score(
        [
            invoice("ON-TIME", due_date=older_settlement),
            invoice(
                "LATE",
                due_date=settlement_date - timedelta(days=30),
            ),
        ],
        [
            payment("ON-TIME", paid_date=older_settlement),
            payment("LATE", paid_date=settlement_date),
        ],
        settings=RiskScoringSettings(min_history_invoices=1),
    )

    assert points(result, "recent_behavior") == expected_points
