from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID

from pydantic import ValidationError

from configuration.schemas import ReminderCap
from db.models import Recommendation, TenantSettings
from db.tenant_access import TenantScopedDataAccess

_DEFAULT_WINDOW_DAYS = 7
_OUTREACH_ACTIONS = frozenset(
    {
        "WHATSAPP",
        "EMAIL",
        "CALL",
        "WHATSAPP_DRAFT",
        "EMAIL_DRAFT",
    }
)
_APPROVED_STATUSES = frozenset({"approved", "edited"})

_ARABIC_TASHKEEL_AND_TATWEEL = re.compile(r"[\u064b-\u065f\u0670\u0640]")
_ARABIC_WORD_CHAR = r"\u0621-\u064a0-9_"
_AR_BOUNDARY_START = rf"(?:^|[^{_ARABIC_WORD_CHAR}])"
_AR_BOUNDARY_END = rf"(?=$|[^{_ARABIC_WORD_CHAR}])"
_AR_PREFIX = r"(?:و|ف)?(?:لل|بال|كال|ال|ب|ل|ك)?"


def _normalize_arabic(text: str) -> str:
    cleaned = _ARABIC_TASHKEEL_AND_TATWEEL.sub("", text)
    cleaned = (
        cleaned.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
    )
    return re.sub(r"\s+", " ", cleaned)


def _ar_word(pattern: str) -> re.Pattern[str]:
    return re.compile(
        rf"{_AR_BOUNDARY_START}{_AR_PREFIX}(?:{pattern}){_AR_BOUNDARY_END}"
    )


def _ar_phrase(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"{_AR_BOUNDARY_START}(?:{pattern}){_AR_BOUNDARY_END}")


def _en_phrase(pattern: str) -> re.Pattern[str]:
    return re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE)


@dataclass(frozen=True)
class DraftViolation:
    category: str
    matched_phrase: str


@dataclass(frozen=True)
class DraftComplianceResult:
    passed: bool
    violations: tuple[DraftViolation, ...] = ()

    def categories(self) -> list[str]:
        return list(dict.fromkeys(violation.category for violation in self.violations))


@dataclass(frozen=True)
class ReminderCapStatus:
    cap: int | None
    recent_count: int
    cap_reached: bool
    window_days: int = _DEFAULT_WINDOW_DAYS


# (category, canonical_label, compiled_pattern, is_arabic)
_COMPLIANCE_RULES: tuple[tuple[str, str, re.Pattern[str], bool], ...] = (
    # Legal threats / intimidation — Arabic
    ("legal_threat", "شرطة", _ar_word(r"شرطه"), True),
    ("legal_threat", "حبس", _ar_word(r"حبس(?:ك|كم|ه|هم)?"), True),
    ("legal_threat", "سجن", _ar_word(r"سجن(?:ك|كم|ه|هم)?"), True),
    ("legal_threat", "قضية", _ar_word(r"قضيه|قضايا"), True),
    ("legal_threat", "محضر", _ar_word(r"محضر|محاضر"), True),
    ("legal_threat", "محكمة", _ar_word(r"محكمه|محاكم"), True),
    (
        "legal_threat",
        "النيابة",
        _ar_phrase(r"(?:و|ف)?(?:ب|ل|ك)?النيابه"),
        True,
    ),
    ("legal_threat", "مقاضاة", _ar_word(r"مقاضاه|مقاضات(?:ك|كم|ه|هم)"), True),
    ("legal_threat", "إنذار قضائي", _ar_phrase(r"(?:ال)?انذار\s+(?:ال)?قضائي"), True),
    ("legal_threat", "حجز قضائي", _ar_phrase(r"(?:ال)?حجز\s+(?:ال)?قضائي"), True),
    ("legal_threat", "قائمة سوداء", _ar_phrase(r"(?:ال)?قائمه\s+(?:ال)?سوداء"), True),
    ("legal_threat", "شيك بدون رصيد", _ar_phrase(r"شيك\s+بدون\s+رصيد"), True),
    (
        "legal_threat",
        "إجراء قانوني",
        _ar_phrase(rf"{_AR_PREFIX}اجراء(?:ات)?\s+(?:ال)?(?:قانوني|قضائي)(?:ه)?"),
        True,
    ),
    (
        "legal_threat",
        "مساءلة قانونية",
        _ar_phrase(rf"{_AR_PREFIX}مساءله\s+(?:ال)?قانونيه"),
        True,
    ),
    # Legal threats / intimidation — English
    ("legal_threat", "legal action", _en_phrase(r"legal\s+action"), False),
    ("legal_threat", "lawsuit", _en_phrase(r"lawsuits?"), False),
    ("legal_threat", "sue you", _en_phrase(r"sue\s+you"), False),
    ("legal_threat", "court", _en_phrase(r"court"), False),
    ("legal_threat", "police", _en_phrase(r"police"), False),
    ("legal_threat", "arrest", _en_phrase(r"arrest(?:ed|ing)?"), False),
    ("legal_threat", "criminal", _en_phrase(r"criminal"), False),
    ("legal_threat", "prosecute", _en_phrase(r"prosecut(?:e|ed|ing|ion)"), False),
    ("legal_threat", "blacklist", _en_phrase(r"blacklist(?:ed|ing)?"), False),
    # Harassment / defamation — Arabic
    ("harassment_or_defamation", "نصاب", _ar_word(r"نصاب(?:ون|ين|ه)?"), True),
    ("harassment_or_defamation", "حرامي", _ar_word(r"حرامي(?:ه)?"), True),
    ("harassment_or_defamation", "فضيحة", _ar_word(r"فضيحه|فضيحت(?:ك|كم)"), True),
    ("harassment_or_defamation", "تشهير", _ar_word(r"تشهير"), True),
    ("harassment_or_defamation", "محتال", _ar_word(r"محتال(?:ون|ين|ه)?"), True),
    # Harassment / defamation — English
    ("harassment_or_defamation", "scammer", _en_phrase(r"scammers?"), False),
    ("harassment_or_defamation", "thief", _en_phrase(r"thief|thieves"), False),
    ("harassment_or_defamation", "fraudster", _en_phrase(r"fraudsters?"), False),
    ("harassment_or_defamation", "shame", _en_phrase(r"shame"), False),
    ("harassment_or_defamation", "expose you", _en_phrase(r"expose\s+you"), False),
    # Unauthorized auto-blocking claims — Arabic
    (
        "unauthorized_auto_blocking",
        "تم إيقاف حسابك تلقائياً",
        _ar_phrase(r"تم\s+ايقاف\s+حسابك(?:م)?\s+تلقائيا"),
        True,
    ),
    (
        "unauthorized_auto_blocking",
        "تم حظر الائتمان تلقائياً",
        _ar_phrase(r"تم\s+حظر\s+الائتمان\s+تلقائيا"),
        True,
    ),
    (
        "unauthorized_auto_blocking",
        "إيقاف الشحن فوراً",
        _ar_phrase(r"(?:تم\s+)?ايقاف\s+الشحن\s+فورا"),
        True,
    ),
    # Unauthorized auto-blocking claims — English
    (
        "unauthorized_auto_blocking",
        "automatically blocked",
        _en_phrase(r"automatically\s+blocked"),
        False,
    ),
    (
        "unauthorized_auto_blocking",
        "credit blocked",
        _en_phrase(r"credit\s+blocked"),
        False,
    ),
    (
        "unauthorized_auto_blocking",
        "account suspended immediately",
        _en_phrase(r"account\s+suspended\s+immediately"),
        False,
    ),
)


def check_draft_compliance(text: str) -> DraftComplianceResult:
    """Deterministic bilingual compliance scanner for collection drafts (FR-24)."""
    if not text or not text.strip():
        return DraftComplianceResult(passed=True, violations=())

    normalized_ar = _normalize_arabic(text)
    violations: list[DraftViolation] = []
    seen: set[tuple[str, str]] = set()

    for category, label, pattern, is_arabic in _COMPLIANCE_RULES:
        haystack = normalized_ar if is_arabic else text
        if pattern.search(haystack):
            key = (category, label)
            if key not in seen:
                seen.add(key)
                violations.append(
                    DraftViolation(category=category, matched_phrase=label)
                )

    return DraftComplianceResult(
        passed=not violations,
        violations=tuple(violations),
    )


def _extract_reminder_cap(
    access: TenantScopedDataAccess,
) -> tuple[int | None, int]:
    tenant_id = getattr(access, "tenant_id", None)
    if tenant_id is None:
        return None, _DEFAULT_WINDOW_DAYS

    settings_record = access.get(TenantSettings, tenant_id)
    if settings_record is None or not isinstance(settings_record.settings, dict):
        return None, _DEFAULT_WINDOW_DAYS

    raw_cap = settings_record.settings.get("reminder_cap")
    if raw_cap is None:
        return None, _DEFAULT_WINDOW_DAYS
    if isinstance(raw_cap, ReminderCap):
        return raw_cap.count, raw_cap.period_days
    if isinstance(raw_cap, dict):
        try:
            parsed = ReminderCap.model_validate(raw_cap)
        except ValidationError:
            return None, _DEFAULT_WINDOW_DAYS
        return parsed.count, parsed.period_days
    if isinstance(raw_cap, int) and not isinstance(raw_cap, bool):
        if raw_cap <= 0:
            return None, _DEFAULT_WINDOW_DAYS
        return raw_cap, _DEFAULT_WINDOW_DAYS
    return None, _DEFAULT_WINDOW_DAYS


def _normalize_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def check_reminder_cap(
    access: TenantScopedDataAccess,
    customer_id: UUID,
    *,
    report_date: date | None = None,
) -> ReminderCapStatus:
    """Evaluate tenant weekly reminder cap against recent approved outreach (AC-013 / FR-29)."""
    cap, window_days = _extract_reminder_cap(access)
    if cap is None:
        return ReminderCapStatus(
            cap=None,
            recent_count=0,
            cap_reached=False,
            window_days=window_days,
        )

    if report_date is None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)
        upper_bound: datetime | None = None
    else:
        cutoff = datetime.combine(
            report_date - timedelta(days=window_days),
            time.min,
            tzinfo=timezone.utc,
        )
        upper_bound = datetime.combine(
            report_date,
            time.max,
            tzinfo=timezone.utc,
        )

    records = access.list(
        Recommendation,
        Recommendation.customer_id == customer_id,
    )
    recent_count = 0
    for rec in records:
        if rec.status not in _APPROVED_STATUSES:
            continue
        if rec.action not in _OUTREACH_ACTIONS:
            continue
        decided_at = getattr(rec, "decided_at", None)
        if not isinstance(decided_at, datetime):
            continue
        decided_utc = _normalize_utc(decided_at)
        if decided_utc < cutoff:
            continue
        if upper_bound is not None and decided_utc > upper_bound:
            continue
        recent_count += 1

    return ReminderCapStatus(
        cap=cap,
        recent_count=recent_count,
        cap_reached=recent_count >= cap,
        window_days=window_days,
    )
