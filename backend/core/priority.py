from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, Sequence

ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")

SuggestedAction = Literal[
    "CALL",
    "WHATSAPP",
    "EMAIL",
    "WAIT",
    "ESCALATE_TO_MANAGER",
    "TALK_TO_SALES_REP",
]
UrgencyReason = Literal[
    "broken_promise_recent",
    "escalation_trigger_crossed",
    "promise_due_soon",
    "follow_up_overdue",
    "default",
]


@dataclass(frozen=True)
class PriorityCandidate:
    customer_id: str
    risk_score: int
    overdue_exposure: Decimal
    urgency_multiplier: Decimal


@dataclass(frozen=True)
class PriorityResult:
    customer_id: str
    raw_priority: Decimal
    priority: int


@dataclass(frozen=True)
class PriorityUrgencySettings:
    broken_promise_multiplier: Decimal = Decimal("2.0")
    broken_promise_window_days: int = 7
    escalation_crossing_multiplier: Decimal = Decimal("2.0")
    escalation_crossing_window_days: int = 7
    upcoming_promise_multiplier: Decimal = Decimal("1.5")
    upcoming_promise_window_days: int = 3
    no_contact_multiplier: Decimal = Decimal("1.5")
    follow_up_interval_days: int = 7
    default_multiplier: Decimal = Decimal("1.0")
    escalation_trigger_days: tuple[int, ...] = (30, 60, 90)


@dataclass(frozen=True)
class UrgencyResult:
    multiplier: Decimal
    reasons: tuple[UrgencyReason, ...]


def calculate_priorities(
    candidates: Sequence[PriorityCandidate],
) -> tuple[PriorityResult, ...]:
    """Calculate exact Decimal raw scores and normalize the current queue to 100."""
    raw_scores: list[tuple[str, Decimal]] = []
    for candidate in candidates:
        if not candidate.customer_id:
            raise ValueError("customer_id must not be empty.")
        if (
            isinstance(candidate.risk_score, bool)
            or not isinstance(candidate.risk_score, int)
            or not 0 <= candidate.risk_score <= 100
        ):
            raise ValueError("risk_score must be an integer from 0 to 100.")
        if (
            not isinstance(candidate.overdue_exposure, Decimal)
            or not candidate.overdue_exposure.is_finite()
            or candidate.overdue_exposure < ZERO
        ):
            raise ValueError("overdue_exposure must be a non-negative finite Decimal.")
        if (
            not isinstance(candidate.urgency_multiplier, Decimal)
            or not candidate.urgency_multiplier.is_finite()
            or candidate.urgency_multiplier <= ZERO
        ):
            raise ValueError("urgency_multiplier must be a positive finite Decimal.")
        raw_scores.append(
            (
                candidate.customer_id,
                Decimal(candidate.risk_score)
                * candidate.overdue_exposure
                * candidate.urgency_multiplier,
            )
        )

    highest_raw = max((score for _customer_id, score in raw_scores), default=ZERO)
    if highest_raw == ZERO:
        # Every candidate has a raw score of zero (for example, every eligible
        # customer has risk score 0). Dividing by the highest raw would divide
        # by zero, so the queue cannot be ranked by relative score. Normalize
        # deterministically using exact Decimal comparison: every customer ties
        # at the shared maximum and receives the top score of 100.
        return tuple(
            PriorityResult(customer_id=customer_id, raw_priority=score, priority=100)
            for customer_id, score in raw_scores
        )

    return tuple(
        PriorityResult(
            customer_id=customer_id,
            raw_priority=score,
            priority=int(round(ONE_HUNDRED * score / highest_raw)),
        )
        for customer_id, score in raw_scores
    )


def calculate_urgency(
    *,
    report_date: date,
    overdue_invoice_due_dates: Sequence[date],
    broken_promise_event_dates: Sequence[date],
    pending_promise_dates: Sequence[date],
    last_contact_date: date | None,
    settings: PriorityUrgencySettings = PriorityUrgencySettings(),
) -> UrgencyResult:
    _validate_urgency_settings(settings)
    reasons: list[UrgencyReason] = []

    if any(
        _within_past_window(
            event_date,
            report_date,
            settings.broken_promise_window_days,
        )
        for event_date in broken_promise_event_dates
    ):
        reasons.append("broken_promise_recent")

    if any(
        due_date < report_date
        and any(
            _within_past_window(
                due_date + timedelta(days=trigger_day),
                report_date,
                settings.escalation_crossing_window_days,
            )
            for trigger_day in settings.escalation_trigger_days
        )
        for due_date in overdue_invoice_due_dates
    ):
        reasons.append("escalation_trigger_crossed")

    upcoming_end = report_date + timedelta(days=settings.upcoming_promise_window_days)
    if any(
        report_date < promise_date <= upcoming_end
        for promise_date in pending_promise_dates
    ):
        reasons.append("promise_due_soon")

    has_overdue_invoice = any(
        due_date < report_date for due_date in overdue_invoice_due_dates
    )
    if has_overdue_invoice and (
        last_contact_date is None
        or (
            last_contact_date <= report_date
            and (report_date - last_contact_date).days
            > settings.follow_up_interval_days
        )
        or last_contact_date > report_date
    ):
        reasons.append("follow_up_overdue")

    applicable_multipliers = [
        multiplier
        for reason, multiplier in (
            ("broken_promise_recent", settings.broken_promise_multiplier),
            ("escalation_trigger_crossed", settings.escalation_crossing_multiplier),
            ("promise_due_soon", settings.upcoming_promise_multiplier),
            ("follow_up_overdue", settings.no_contact_multiplier),
        )
        if reason in reasons
    ]
    if applicable_multipliers:
        multiplier = max(applicable_multipliers)
    else:
        multiplier = settings.default_multiplier
        reasons.append("default")

    return UrgencyResult(multiplier=multiplier, reasons=tuple(reasons))


def choose_suggested_action(
    *,
    tier: str,
    risk_level: str,
    max_days_overdue: int,
    has_pending_promise_within_grace: bool,
    preferred_channel: str | None,
    manager_escalation_days: int,
) -> SuggestedAction:
    if max_days_overdue < 0:
        raise ValueError("max_days_overdue must not be negative.")
    if manager_escalation_days <= 0:
        raise ValueError("manager_escalation_days must be greater than zero.")

    if tier == "strategic":
        return "TALK_TO_SALES_REP"
    if risk_level == "CRITICAL" or max_days_overdue >= manager_escalation_days:
        return "ESCALATE_TO_MANAGER"
    if has_pending_promise_within_grace:
        return "WAIT"
    if preferred_channel is not None:
        channel_actions: dict[str, SuggestedAction] = {
            "call": "CALL",
            "whatsapp": "WHATSAPP",
            "email": "EMAIL",
        }
        try:
            return channel_actions[preferred_channel]
        except KeyError as exc:
            raise ValueError("Unsupported preferred channel.") from exc
    if max_days_overdue <= 7 and risk_level in {"LOW", "MEDIUM"}:
        return "WHATSAPP"
    return "CALL"


def requires_manager_review(
    max_days_overdue: int,
    *,
    first_escalation_trigger_days: int,
) -> bool:
    if max_days_overdue < 0:
        raise ValueError("max_days_overdue must not be negative.")
    if first_escalation_trigger_days <= 0:
        raise ValueError("first_escalation_trigger_days must be greater than zero.")
    return max_days_overdue > first_escalation_trigger_days


def _within_past_window(event_date: date, report_date: date, days: int) -> bool:
    return report_date - timedelta(days=days) <= event_date <= report_date


def _validate_urgency_settings(settings: PriorityUrgencySettings) -> None:
    multipliers = (
        settings.broken_promise_multiplier,
        settings.escalation_crossing_multiplier,
        settings.upcoming_promise_multiplier,
        settings.no_contact_multiplier,
        settings.default_multiplier,
    )
    if any(not value.is_finite() or value <= ZERO for value in multipliers):
        raise ValueError("Urgency multipliers must be positive finite Decimals.")
    windows = (
        settings.broken_promise_window_days,
        settings.escalation_crossing_window_days,
        settings.upcoming_promise_window_days,
        settings.follow_up_interval_days,
    )
    if any(days <= 0 for days in windows):
        raise ValueError("Urgency windows and intervals must be positive.")
    if not settings.escalation_trigger_days or any(
        day <= 0 for day in settings.escalation_trigger_days
    ):
        raise ValueError("Escalation trigger days must be positive and non-empty.")
