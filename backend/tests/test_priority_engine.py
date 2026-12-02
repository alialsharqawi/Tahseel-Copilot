from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from core.priority import (
    PriorityCandidate,
    PriorityUrgencySettings,
    calculate_priorities,
    calculate_urgency,
    choose_suggested_action,
    requires_manager_review,
)


AS_OF = date(2026, 12, 2)


def test_priority_normalizes_top_account_and_preserves_relative_scores() -> None:
    results = calculate_priorities(
        [
            PriorityCandidate(
                customer_id="smaller",
                risk_score=50,
                overdue_exposure=Decimal("100"),
                urgency_multiplier=Decimal("1"),
            ),
            PriorityCandidate(
                customer_id="largest",
                risk_score=100,
                overdue_exposure=Decimal("200"),
                urgency_multiplier=Decimal("1"),
            ),
        ]
    )

    assert [(result.customer_id, result.priority) for result in results] == [
        ("smaller", 25),
        ("largest", 100),
    ]


def test_equal_and_zero_raw_priorities_are_deterministic() -> None:
    tied = PriorityCandidate(
        customer_id="a",
        risk_score=10,
        overdue_exposure=Decimal("20"),
        urgency_multiplier=Decimal("1.5"),
    )
    tied_results = calculate_priorities([tied, tied])
    zero_results = calculate_priorities(
        [
            PriorityCandidate(
                customer_id="zero",
                risk_score=0,
                overdue_exposure=Decimal("20"),
                urgency_multiplier=Decimal("1"),
            )
        ]
    )

    assert [result.priority for result in tied_results] == [100, 100]
    assert [result.priority for result in zero_results] == [100]


def test_all_zero_risk_queue_normalizes_to_equal_top_priority() -> None:
    results = calculate_priorities(
        [
            PriorityCandidate(
                customer_id="zero-a",
                risk_score=0,
                overdue_exposure=Decimal("400"),
                urgency_multiplier=Decimal("2.0"),
            ),
            PriorityCandidate(
                customer_id="zero-b",
                risk_score=0,
                overdue_exposure=Decimal("10"),
                urgency_multiplier=Decimal("1.0"),
            ),
            PriorityCandidate(
                customer_id="zero-c",
                risk_score=0,
                overdue_exposure=Decimal("100"),
                urgency_multiplier=Decimal("1.5"),
            ),
        ]
    )

    # Every raw score is zero (risk 0 for every eligible customer), so
    # dividing by the highest raw would divide by zero. The queue normalizes
    # deterministically: all customers tie at the shared maximum and receive
    # the top score, while raw priorities stay at zero.
    assert [
        (result.customer_id, result.raw_priority, result.priority) for result in results
    ] == [
        ("zero-a", Decimal("0"), 100),
        ("zero-b", Decimal("0"), 100),
        ("zero-c", Decimal("0"), 100),
    ]


@pytest.mark.parametrize(
    ("risk_score", "exposure", "urgency"),
    [
        (-1, Decimal("10"), Decimal("1")),
        (101, Decimal("10"), Decimal("1")),
        (10, Decimal("-1"), Decimal("1")),
        (10, Decimal("10"), Decimal("0")),
        (10, Decimal("NaN"), Decimal("1")),
    ],
)
def test_priority_rejects_invalid_candidate_values(
    risk_score: int,
    exposure: Decimal,
    urgency: Decimal,
) -> None:
    with pytest.raises(ValueError):
        calculate_priorities(
            [
                PriorityCandidate(
                    customer_id="invalid",
                    risk_score=risk_score,
                    overdue_exposure=exposure,
                    urgency_multiplier=urgency,
                )
            ]
        )


def test_recent_broken_promise_uses_grace_boundary_event_date() -> None:
    result = calculate_urgency(
        report_date=AS_OF,
        overdue_invoice_due_dates=(),
        broken_promise_event_dates=(AS_OF - timedelta(days=7),),
        pending_promise_dates=(),
        last_contact_date=AS_OF - timedelta(days=1),
    )

    assert result.multiplier == Decimal("2.0")
    assert result.reasons == ("broken_promise_recent",)


def test_escalation_trigger_crossed_within_configured_window() -> None:
    trigger_day = AS_OF - timedelta(days=7)
    due_date = trigger_day - timedelta(days=30)

    result = calculate_urgency(
        report_date=AS_OF,
        overdue_invoice_due_dates=(due_date,),
        broken_promise_event_dates=(),
        pending_promise_dates=(),
        last_contact_date=AS_OF,
    )

    assert result.multiplier == Decimal("2.0")
    assert result.reasons == ("escalation_trigger_crossed",)


def test_upcoming_promise_window_excludes_today_and_includes_day_three() -> None:
    result = calculate_urgency(
        report_date=AS_OF,
        overdue_invoice_due_dates=(),
        broken_promise_event_dates=(),
        pending_promise_dates=(AS_OF, AS_OF + timedelta(days=3)),
        last_contact_date=AS_OF,
    )

    assert result.multiplier == Decimal("1.5")
    assert result.reasons == ("promise_due_soon",)


def test_no_contact_requires_strictly_more_than_follow_up_interval() -> None:
    at_boundary = calculate_urgency(
        report_date=AS_OF,
        overdue_invoice_due_dates=(AS_OF - timedelta(days=1),),
        broken_promise_event_dates=(),
        pending_promise_dates=(),
        last_contact_date=AS_OF - timedelta(days=7),
    )
    never_contacted = calculate_urgency(
        report_date=AS_OF,
        overdue_invoice_due_dates=(AS_OF - timedelta(days=1),),
        broken_promise_event_dates=(),
        pending_promise_dates=(),
        last_contact_date=None,
    )
    after_boundary = calculate_urgency(
        report_date=AS_OF,
        overdue_invoice_due_dates=(AS_OF - timedelta(days=1),),
        broken_promise_event_dates=(),
        pending_promise_dates=(),
        last_contact_date=AS_OF - timedelta(days=8),
    )

    assert at_boundary.multiplier == Decimal("1.0")
    assert never_contacted.multiplier == Decimal("1.5")
    assert after_boundary.multiplier == Decimal("1.5")


def test_urgency_uses_highest_multiplier_and_lists_all_matching_reasons() -> None:
    result = calculate_urgency(
        report_date=AS_OF,
        overdue_invoice_due_dates=(
            AS_OF - timedelta(days=30),
            AS_OF - timedelta(days=1),
        ),
        broken_promise_event_dates=(AS_OF,),
        pending_promise_dates=(AS_OF + timedelta(days=1),),
        last_contact_date=AS_OF - timedelta(days=8),
    )

    assert result.multiplier == Decimal("2.0")
    assert result.reasons == (
        "broken_promise_recent",
        "escalation_trigger_crossed",
        "promise_due_soon",
        "follow_up_overdue",
    )


def test_urgency_uses_highest_configured_multiplier_across_event_types() -> None:
    result = calculate_urgency(
        report_date=AS_OF,
        overdue_invoice_due_dates=(AS_OF - timedelta(days=1),),
        broken_promise_event_dates=(AS_OF,),
        pending_promise_dates=(),
        last_contact_date=AS_OF - timedelta(days=8),
        settings=PriorityUrgencySettings(no_contact_multiplier=Decimal("3.0")),
    )

    assert result.multiplier == Decimal("3.0")
    assert result.reasons == ("broken_promise_recent", "follow_up_overdue")


def test_urgency_defaults_when_events_are_missing_or_outside_windows() -> None:
    result = calculate_urgency(
        report_date=AS_OF,
        overdue_invoice_due_dates=(),
        broken_promise_event_dates=(AS_OF + timedelta(days=1),),
        pending_promise_dates=(AS_OF + timedelta(days=4),),
        last_contact_date=AS_OF + timedelta(days=1),
        settings=PriorityUrgencySettings(),
    )

    assert result.multiplier == Decimal("1.0")
    assert result.reasons == ("default",)


@pytest.mark.parametrize(
    ("tier", "risk", "days", "pending", "channel", "manager_days", "expected"),
    [
        ("strategic", "CRITICAL", 120, True, "email", 90, "TALK_TO_SALES_REP"),
        ("regular", "CRITICAL", 10, True, "email", 90, "ESCALATE_TO_MANAGER"),
        ("regular", "LOW", 90, True, None, 90, "ESCALATE_TO_MANAGER"),
        ("regular", "LOW", 10, True, "email", 90, "WAIT"),
        ("regular", "LOW", 10, False, "call", 90, "CALL"),
        ("regular", "LOW", 10, False, "whatsapp", 90, "WHATSAPP"),
        ("regular", "LOW", 10, False, "email", 90, "EMAIL"),
        ("regular", "MEDIUM", 7, False, None, 90, "WHATSAPP"),
        ("regular", "HIGH", 7, False, None, 90, "CALL"),
        ("regular", "LOW", 8, False, None, 90, "CALL"),
    ],
)
def test_suggested_action_rules_and_precedence(
    tier: str,
    risk: str,
    days: int,
    pending: bool,
    channel: str | None,
    manager_days: int,
    expected: str,
) -> None:
    assert (
        choose_suggested_action(
            tier=tier,
            risk_level=risk,
            max_days_overdue=days,
            has_pending_promise_within_grace=pending,
            preferred_channel=channel,
            manager_escalation_days=manager_days,
        )
        == expected
    )


def test_manager_review_is_separate_and_strictly_exceeds_first_trigger() -> None:
    assert not requires_manager_review(30, first_escalation_trigger_days=30)
    assert requires_manager_review(31, first_escalation_trigger_days=30)
