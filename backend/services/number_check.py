"""Numeric post-check for agent answers (FR-19, T-043, Decision Log D48).

Pure module: no database, no LLM, no arithmetic. Every factual numeric value in a
user-facing answer must have provenance in a successful, schema-validated result
from a registered tool called during the current run. Units are preserved and
values are compared exactly; no rounding, tolerance, or unit conversion. Numeric
formatting is normalized only when the source schema establishes an unambiguous
locale/format. Ambiguous values such as ``1,234`` are not guessed. Dates are one
whole typed value (preferably ISO); IDs and versions are indivisible strings
matched exactly against their corresponding identifier fields, and their digits
never substantiate a numeric quantity.

User prompt, conversation history/summary, model knowledge, and tool errors are
never provenance. Extracted values are inspected in memory only; the persistable
form (:meth:`PostCheckResult.persistable`) omits value text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

KIND_NUMBER = "number"
KIND_PERCENTAGE = "percentage"
KIND_DATE = "date"
KIND_IDENTIFIER = "identifier"

OUTCOME_PASSED = "passed"
OUTCOME_UNSUPPORTED = "unsupported_numbers"

# Typed ISO date / date-time; matched as one whole value, never split into digits.
_DATE_RE = re.compile(
    r"\b\d{4}-\d{2}-\d{2}"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?(?![\w])"
)
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
# Semantic versions such as 1.2.3 / v1.2.3 / 1.2.3-rc1: indivisible identifiers.
_VERSION_RE = re.compile(
    r"(?<![\w.])v?\d+(?:\.\d+){2,}(?:-[A-Za-z0-9.]+)?(?![\w]|\.\d)"
)
# Alphanumeric identifiers containing at least one digit and one letter
# (CUS-001, INV-2024-001, SD-003, abc123, 123abc, invoice_42); not plain numbers.
_ID_DIGITS = r"0-9\u0660-\u0669\u06f0-\u06f9"
_ID_CHARS = rf"A-Za-z{_ID_DIGITS}._-"
_IDENTIFIER_RE = re.compile(
    rf"\b(?=[{_ID_CHARS}]*[{_ID_DIGITS}])(?=[{_ID_CHARS}]*[A-Za-z])"
    rf"[A-Za-z{_ID_DIGITS}]+(?:[-_.][A-Za-z{_ID_DIGITS}]+)+\b"
    rf"|\b[A-Za-z]+[{_ID_DIGITS}]+[A-Za-z{_ID_DIGITS}]*\b"
    rf"|\b[{_ID_DIGITS}]+[A-Za-z]+[A-Za-z{_ID_DIGITS}]*\b"
)
# Numeric-ish token scan; grouping/decimal separators kept for ambiguity
# classification; trailing sentence punctuation trimmed afterwards.
_NUM_TOKEN_RE = re.compile(r"(?<![\w.+-])[-+]?\d[\d.,]*")
_PERCENT_RE = re.compile(r"^\s*%")
_NUMBER_WORDS = """
zero one two three four five six seven eight nine ten eleven twelve thirteen
fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty
sixty seventy eighty ninety hundred thousand million billion trillion first
second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth
thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth
twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth
hundredth thousandth millionth half quarter couple couples dozen dozens
صفر واحد واحدة واحده اثنان اثنتان اثنين اثنتين اثنا اثنتا اتنين
اتنتين ثلاث ثلاثة ثلاثه تلات تلاتة أربعة اربعة أربعه اربعه أربع اربع خمسة
خمسه خمس ستة سته ست سبعة سبعه سبع ثمانية تمانيه ثمانيه ثمان تسعة تسعه تسع
عشرة عشره عشر عشرون عشرين ثلاثون ثلاثين أربعون اربعون أربعين اربعين خمسون
خمسين ستون ستين سبعون سبعين ثمانون ثمانين تسعون تسعين مئة مائة مئات ألف آلاف
مليون ملايين مليار مليارات نصف ربع دزينة
"""
# Non-monetary Arabic courtesy idioms where "ألف" is a polite greeting, not a quantity.
_ARABIC_COURTESY_IDIOM_RE = re.compile(r"(?<!\w)ألف\s+(?:شكر|مبروك|سلامة|تحية)(?!\w)")
_NUMBER_WORD_RE = re.compile(
    r"(?<!\w)(?:"
    + "|".join(
        re.escape(word) for word in sorted(_NUMBER_WORDS.split(), key=len, reverse=True)
    )
    + r")(?!\w)",
    re.IGNORECASE,
)
_NON_ISO_DATE_RE = re.compile(
    r"(?<!\d)(?:\d{4}[./-]\d{1,2}[./-]\d{1,2}"
    r"|\d{1,2}[./-]\d{1,2}[./-]\d{2,4})(?!\d)"
)

# Currency / unit words recognized adjacent to a number (units are preserved;
# no unit conversion is ever performed). Lower-cased canonical form.
_UNIT_WORDS = (
    "egp",
    "l.e.",
    "l.e",
    "le",
    "usd",
    "eur",
    "sar",
    "aed",
    "gbp",
    "kg",
    "kilogram",
    "kilograms",
    "g",
    "gram",
    "grams",
    "mg",
    "lb",
    "lbs",
    "oz",
    "km",
    "m",
    "cm",
    "mm",
    "l",
    "liter",
    "liters",
    "litre",
    "litres",
    "ml",
    "ج.م.",
    "ج.م",
    "جنيهات",
    "جنيهاً",
    "جنيها",
    "جنيه",
    "جنية",
    "day",
    "days",
    "يومًا",
    "يوما",
    "يوم",
    "أيام",
    "ايام",
    "week",
    "weeks",
    "month",
    "months",
    "year",
    "years",
    "hour",
    "hours",
    "ساعة",
    "ساعات",
)
_PREFIX_CURRENCY_ASCII = ("egp", "l.e.", "l.e", "le", "usd", "eur", "sar", "aed", "gbp")
_PREFIX_CURRENCY_ARABIC = ("ج.م.", "ج.م")
_UNIT_WORDS_ASCII = tuple(
    sorted((u for u in _UNIT_WORDS if u.isascii()), key=len, reverse=True)
)
_UNIT_WORDS_ARABIC = tuple(
    sorted((u for u in _UNIT_WORDS if not u.isascii()), key=len, reverse=True)
)
_UNIT_RE = re.compile(
    r"\s*(" + "|".join(re.escape(u) for u in _UNIT_WORDS_ASCII) + r")(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_UNIT_RE_ARABIC = (
    re.compile(
        r"\s*(" + "|".join(re.escape(u) for u in _UNIT_WORDS_ARABIC) + r")(?![\w])"
    )
    if _UNIT_WORDS_ARABIC
    else None
)
_PREFIX_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])("
    + "|".join(
        re.escape(u) for u in sorted(_PREFIX_CURRENCY_ASCII, key=len, reverse=True)
    )
    + r")\s*$",
    re.IGNORECASE,
)
_PREFIX_UNIT_RE_ARABIC = re.compile(
    r"(?<!\w)("
    + "|".join(
        re.escape(u) for u in sorted(_PREFIX_CURRENCY_ARABIC, key=len, reverse=True)
    )
    + r")\s*$"
)
_UNIT_CANONICAL_ALIASES: dict[str, str] = {
    "egp": "egp",
    "le": "egp",
    "l.e": "egp",
    "l.e.": "egp",
    "ج.م": "egp",
    "ج.م.": "egp",
    "جنيه": "egp",
    "جنية": "egp",
    "جنيها": "egp",
    "جنيهاً": "egp",
    "جنيهات": "egp",
    "day": "days",
    "days": "days",
    "يوم": "days",
    "يوما": "days",
    "يومًا": "days",
    "أيام": "days",
    "ايام": "days",
}
# Standard Western comma-thousands grouping (e.g., 1,234 / 1,234.56 / 50,000 / 1,250,000.00).
_STANDARD_COMMA_GROUPED_RE = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
# Markdown list-numbering syntax at line start; the only ignored syntax.
_MD_LIST_RE = re.compile(r"(?m)^\s*\d+[.)]\s+")


@dataclass(frozen=True)
class SourcePointer:
    """Pointer to a schema-validated tool result field; carries no value text."""

    tool_call_id: str
    tool_name: str
    result_ref: str

    def as_dict(self) -> dict[str, str]:
        return {
            "tool_call_id": self.tool_call_id,
            "tool_name": self.tool_name,
            "result_ref": self.result_ref,
        }


@dataclass(frozen=True)
class ProvenanceEntry:
    """In-memory provenance from a successful schema-validated registered tool."""

    kind: str
    normalized: str
    unit: str | None
    source_pointer: SourcePointer
    locale: str | None = None  # source-schema-established locale/format hint


@dataclass(frozen=True)
class ValueMatch:
    """One checked value. ``value``/``normalized`` are in-memory only."""

    value: str
    normalized: str | None
    kind: str
    matched: bool
    unit: str | None
    source_pointer: SourcePointer | None
    reason: str | None = None

    def persistable(self) -> dict[str, Any]:
        """No value text; outcome + source reference only (D48 audit privacy)."""
        return {
            "kind": self.kind,
            "matched": self.matched,
            "unit": self.unit,
            "source_pointer": (
                self.source_pointer.as_dict() if self.source_pointer else None
            ),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class PostCheckResult:
    outcome: str
    checked: tuple[ValueMatch, ...] = field(default_factory=tuple)
    repair_attempted: bool = False

    @property
    def passed(self) -> bool:
        return self.outcome == OUTCOME_PASSED

    @property
    def unmatched_count(self) -> int:
        return sum(1 for c in self.checked if not c.matched)

    def unmatched_values(self) -> list[str]:
        """In-memory only; never persisted or audited."""
        return [c.value for c in self.checked if not c.matched]

    def persistable(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "repair_attempted": self.repair_attempted,
            "extracted_count": len(self.checked),
            "unmatched_count": self.unmatched_count,
            "checked": [c.persistable() for c in self.checked],
        }


def _canonical_decimal(token: str) -> Decimal | None:
    if any(char.isdecimal() and not ("0" <= char <= "9") for char in token):
        return None
    try:
        value = Decimal(token)
    except InvalidOperation:
        return None
    if value.is_nan() or value.is_infinite():
        return None
    return value


def _canonical_decimal_str(value: Decimal) -> str:
    if value == 0:
        return "0"
    text = format(value.normalize(), "f")
    return text


def _decimal_from_normalized(normalized: str | None) -> Decimal | None:
    if normalized is None:
        return None
    try:
        return Decimal(normalized)
    except InvalidOperation:
        return None


def _classify_numeric_token(raw: str) -> tuple[str | None, str | None, str]:
    """Return (normalized_or_ambiguous, reason, canonical_string).

    normalized is None when the token is ambiguous; exact compare otherwise.
    """
    token = raw.strip().rstrip(".,").lstrip("+")
    negative = token.startswith("-")
    body = token[1:] if negative else token
    sign = "-" if negative else ""
    has_comma = "," in body
    has_dot = "." in body

    # Plain canonical forms and unambiguous standard comma-thousands grouping
    # (e.g., 1,234 / 1,234.56 / 50,000 / 1,250,000.00).
    if not has_comma and not has_dot:
        value = _canonical_decimal(sign + body)
        if value is None:
            return None, "not_a_number", token
        return _canonical_decimal_str(value), None, token
    if has_comma:
        if _STANDARD_COMMA_GROUPED_RE.fullmatch(body):
            value = _canonical_decimal(sign + body.replace(",", ""))
            if value is not None:
                return _canonical_decimal_str(value), None, token
        # e.g. 1.234,56 / 12,34 / 1,23: ambiguous grouping/decimal; do not guess.
        return None, "ambiguous_format", token
    # single-dot forms like 1.234: canonical JSON decimal, no grouping guessing
    value = _canonical_decimal(sign + body)
    if value is None:
        return None, "not_a_number", token
    # `1.234.567`-style double-dot would not reach here (extraction captures it
    # whole; Decimal would fail) -> not_a_number; never split into pieces.
    return _canonical_decimal_str(value), None, token


# strict grouping+decimal syntax per locale family (schema-established only)
_WESTERN_GROUPED_RE = re.compile(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?")
_EUROPEAN_GROUPED_RE = re.compile(r"(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d+)?")


def _apply_source_locale(token: str, locale: str | None) -> Decimal | None:
    """Normalize formatting only when source schema establishes the format.

    Conservative: never guesses. Western-grouped sources use `,` grouping with
    `.` decimal; comma-decimal sources use `.` grouping with `,` decimal.
    """
    if not locale:
        return None
    loc = locale.lower().replace("_", "-")
    sign = "-" if token.startswith("-") else ""
    body = token.lstrip("+-")
    if loc in {"en-us", "us", "en", "western", "dot-decimal", "decimal-dot"}:
        # valid comma thousands grouping + optional dot decimal; no guessing
        if not _WESTERN_GROUPED_RE.fullmatch(body):
            return None
        canonical = body.replace(",", "")
        return _canonical_decimal(sign + canonical)
    if loc in {"de", "de-de", "eu", "european", "comma-decimal", "decimal-comma"}:
        # valid dot thousands grouping + optional comma decimal; no guessing
        if not _EUROPEAN_GROUPED_RE.fullmatch(body):
            return None
        int_part, sep, frac = body.rpartition(",")
        int_part = int_part.replace(".", "")
        canonical = int_part + "." + frac if sep else body.replace(".", "")
        return _canonical_decimal(sign + canonical)
    if loc in {"ar", "ar-eg", "arabic"}:
        if "," in body or "." in body:
            return None
        return _canonical_decimal(sign + body)
    return None


def extract_numbers(text: str) -> list[tuple[str, str, str | None, str | None]]:
    """Extract (raw, kind, unit, normalized_or_None) factual numeric values.

    Dates are extracted as one whole typed value and removed from numeric
    scanning; IDs/versions are indivisible and their digits are not numbers;
    only Markdown list-numbering syntax is ignored.
    """
    if not text:
        return []
    working = _MD_LIST_RE.sub(" ", text)
    extracted: list[tuple[str, str, str | None, str | None]] = []

    def _shield(match: re.Match[str]) -> str:
        return " " * len(match.group(0))

    # 1) dates first (whole typed value; ISO preferred); protect from number scan
    for match in _DATE_RE.finditer(working):
        raw = match.group(0)
        normalized = _normalize_date(raw)
        extracted.append((raw, KIND_DATE, None, normalized))
    working = _DATE_RE.sub(_shield, working)

    # 2) identifiers; protect their digits from date/numeric scanning
    for regex in (_UUID_RE, _VERSION_RE, _IDENTIFIER_RE):
        for match in regex.finditer(working):
            raw = match.group(0)
            extracted.append((raw, KIND_IDENTIFIER, None, raw))
        working = regex.sub(_shield, working)

    # Non-ISO date forms are not split into independently matchable numbers.
    for match in _NON_ISO_DATE_RE.finditer(working):
        extracted.append((match.group(0), KIND_DATE, None, None))
    working = _NON_ISO_DATE_RE.sub(_shield, working)

    # Shield non-monetary Arabic courtesy idioms (e.g. "ألف شكر") before number-word scan.
    working = _ARABIC_COURTESY_IDIOM_RE.sub(_shield, working)

    # Number words cannot be matched safely without a locale-aware parser.
    # Keep them visible to the post-check so they fail closed instead of
    # escaping provenance verification.
    for match in _NUMBER_WORD_RE.finditer(working):
        extracted.append((match.group(0), KIND_NUMBER, None, None))
    working = _NUMBER_WORD_RE.sub(_shield, working)

    # A hyphen between digits is a range separator, not a negative sign.
    working = re.sub(r"(?<=\d)\s*[-–—]\s*(?=\d)", " ", working)

    # 4) numeric tokens in the remaining text; trim trailing punctuation
    for match in _NUM_TOKEN_RE.finditer(working):
        raw_token = match.group(0).rstrip(".,")
        if not raw_token or raw_token in {"+", "-"}:
            continue
        rest = working[match.end() :]
        before = working[: match.start()]
        kind = KIND_NUMBER
        unit: str | None = None
        if _PERCENT_RE.match(rest):
            kind = KIND_PERCENTAGE
            unit = "%"
        else:
            unit_match = _UNIT_RE.match(rest) or (
                _UNIT_RE_ARABIC.match(rest) if _UNIT_RE_ARABIC else None
            )
            if unit_match:
                unit = _canonical_unit(unit_match.group(1))
            else:
                prefix_match = _PREFIX_UNIT_RE.search(
                    before
                ) or _PREFIX_UNIT_RE_ARABIC.search(before)
                if prefix_match:
                    unit = _canonical_unit(prefix_match.group(1))
        normalized, _reason, _canon = _classify_numeric_token(raw_token)
        raw = raw_token + ("%" if kind == KIND_PERCENTAGE else "")
        extracted.append((raw, kind, unit, normalized))
    return extracted


def _canonical_unit(unit: str) -> str:
    lowered = unit.strip().lower()
    return _UNIT_CANONICAL_ALIASES.get(lowered, lowered)


# strict full ISO date-time (supported structure); ranges validated by datetime
_ISO_DATE_ONLY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ISO_DT_FULL_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]"
    r"(?:[01]\d|2[0-3]):[0-5]\d"  # valid time HH:MM
    r"(?::[0-5]\d(?:\.\d+)?)?"  # valid optional seconds + fraction
    r"(?:Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d)?"  # valid optional tz offset; no conversion
)


def _normalize_date(raw: str) -> str | None:
    """Validate the COMPLETE ISO date/date-time; preserve original typed value.

    Rejects invalid dates, invalid times, and invalid timezone offsets; no
    timezone conversion; a malformed value is not provenance. One whole typed
    value; never split into numeric components. Valid `Z` accepted (Python
    3.11+); `Z` normalized to `+00:00` only for validation, output unchanged.
    """
    token = raw.strip()
    if not token.isascii():
        return None
    if _ISO_DATE_ONLY_RE.fullmatch(token):
        try:
            date.fromisoformat(token)
        except ValueError:
            return None
        return token
    if not _ISO_DT_FULL_RE.fullmatch(token):
        return None
    candidate = token
    if candidate.endswith("Z") or candidate.endswith("z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        datetime.fromisoformat(candidate)
    except ValueError:
        return None
    return token


def _schema_unit(schema: dict[str, Any] | None) -> str | None:
    if not schema:
        return None
    unit = schema.get("unit")
    if isinstance(unit, str):
        return _canonical_unit(unit)
    fmt = schema.get("format")
    if isinstance(fmt, str) and fmt.lower() in {"percent", "percentage"}:
        return "%"
    return None


def _schema_locale(schema: dict[str, Any] | None) -> str | None:
    if not schema:
        return None
    for key in ("locale", "format"):
        value = schema.get(key)
        # return the schema-established value; _apply_source_locale accepts only
        # known locale families and returns None for anything else (no guessing)
        if isinstance(value, str) and value.strip():
            return value
    return None


def provenance_from_result(
    *,
    tool_call_id: str,
    tool_name: str,
    output: Any,
    output_schema: dict[str, Any] | None = None,
) -> list[ProvenanceEntry]:
    """Build in-memory provenance from a successful schema-validated result.

    Only call after output-schema validation passes. Numeric JSON fields, numeric
    strings, whole ISO dates, and indivisible identifier values are collected
    with stable JSON-pointer source references. No raw output is persisted.
    """
    entries: list[ProvenanceEntry] = []

    def visit(
        node: Any,
        pointer: str,
        schema: dict[str, Any] | None,
        field_name: str | None = None,
    ) -> None:
        schema = schema or {}
        if isinstance(node, bool) or node is None:
            return
        field = field_name.lower() if field_name else ""
        is_id_field = (
            schema.get("format")
            in {
                "uuid",
                "identifier",
                "id",
                "version",
            }
            or field in {"id", "version", "no", "code", "sku", "ref", "reference"}
            or field.endswith(
                (
                    "_id",
                    "_ids",
                    "_number",
                    "_numbers",
                    "_no",
                    "_code",
                    "_sku",
                    "_ref",
                    "_reference",
                    "_key",
                    "_keys",
                )
            )
        )
        if isinstance(node, (int, float)):
            if is_id_field:
                _add_identifier(str(node), pointer, tool_call_id, tool_name, entries)
                return
            value = _canonical_decimal(str(node))
            if value is not None:
                fmt = schema.get("format")
                kind = (
                    KIND_PERCENTAGE if fmt in {"percent", "percentage"} else KIND_NUMBER
                )
                entries.append(
                    ProvenanceEntry(
                        kind=kind,
                        normalized=_canonical_decimal_str(value),
                        unit=_schema_unit(schema),
                        source_pointer=SourcePointer(
                            tool_call_id, tool_name, pointer or "/"
                        ),
                        locale=_schema_locale(schema),
                    )
                )
            return
        if isinstance(node, str):
            # Identifiers are provenance only in corresponding identifier fields.
            trimmed = node.strip()
            if trimmed and is_id_field:
                _add_identifier(trimmed, pointer, tool_call_id, tool_name, entries)
                return
            # whole ISO date value
            date_match = _DATE_RE.fullmatch(trimmed)
            if date_match:
                normalized = _normalize_date(trimmed)
                if normalized is not None:
                    entries.append(
                        ProvenanceEntry(
                            kind=KIND_DATE,
                            normalized=normalized,
                            unit=None,
                            source_pointer=SourcePointer(
                                tool_call_id, tool_name, pointer or "/"
                            ),
                        )
                    )
            elif schema.get("format") in {"date", "date-time"} and _normalize_date(
                trimmed
            ):
                entries.append(
                    ProvenanceEntry(
                        kind=KIND_DATE,
                        normalized=_normalize_date(trimmed),
                        unit=None,
                        source_pointer=SourcePointer(
                            tool_call_id, tool_name, pointer or "/"
                        ),
                    )
                )
            # numeric strings / embedded numeric content
            for raw, kind, unit, normalized in extract_numbers(trimmed):
                if kind == KIND_IDENTIFIER:
                    continue  # already collected above
                if kind == KIND_DATE:
                    if not date_match and normalized is not None:
                        entries.append(
                            ProvenanceEntry(
                                kind=KIND_DATE,
                                normalized=normalized,
                                unit=None,
                                source_pointer=SourcePointer(
                                    tool_call_id, tool_name, pointer or "/"
                                ),
                            )
                        )
                    continue
                # numeric string inside output; source schema may fix format
                effective = normalized
                if effective is None:
                    schema_locale = _schema_locale(schema)
                    if schema_locale:
                        rescued = _apply_source_locale(raw, schema_locale)
                        effective = (
                            _canonical_decimal_str(rescued)
                            if rescued is not None
                            else None
                        )
                if effective is None:
                    continue  # ambiguous source string is not provenance
                source_unit = unit or _schema_unit(schema)
                entries.append(
                    ProvenanceEntry(
                        kind=kind,
                        normalized=effective,
                        unit=source_unit,
                        source_pointer=SourcePointer(
                            tool_call_id, tool_name, pointer or "/"
                        ),
                        locale=_schema_locale(schema),
                    )
                )
            return
        if isinstance(node, list):
            for index, item in enumerate(node):
                visit(
                    item,
                    f"{pointer}/{index}",
                    schema.get("items") if isinstance(schema, dict) else None,
                    field_name,
                )
            return
        if isinstance(node, dict):
            properties = (
                schema.get("properties", {}) if isinstance(schema, dict) else {}
            )
            for key, value in node.items():
                escaped = str(key).replace("~", "~0").replace("/", "~1")
                child_schema = (
                    properties.get(key) if isinstance(properties, dict) else None
                )
                visit(value, f"{pointer}/{escaped}", child_schema, str(key))
            return

    visit(output, "", output_schema)
    return entries


def _add_identifier(
    raw: str,
    pointer: str,
    tool_call_id: str,
    tool_name: str,
    entries: list[ProvenanceEntry],
) -> None:
    entries.append(
        ProvenanceEntry(
            kind=KIND_IDENTIFIER,
            normalized=raw,
            unit=None,
            source_pointer=SourcePointer(tool_call_id, tool_name, pointer or "/"),
        )
    )


def _match_one(
    kind: str,
    normalized: str | None,
    unit: str | None,
    provenance: list[ProvenanceEntry],
) -> SourcePointer | None:
    if normalized is None:
        return None
    if kind in (KIND_NUMBER, KIND_PERCENTAGE):
        target = _decimal_from_normalized(normalized)
        if target is None:
            return None
        for entry in provenance:
            if entry.kind != kind:
                continue
            candidate = _decimal_from_normalized(entry.normalized)
            if candidate is None:
                continue
            if candidate != target:
                continue  # exact value comparison; no rounding/tolerance/conversion
            # Unit presence and value must match exactly.
            if entry.unit != unit:
                continue
            return entry.source_pointer
        return None
    for entry in provenance:
        if entry.kind != kind:
            continue
        if entry.normalized != normalized:
            continue
        return entry.source_pointer
    return None


def post_check(
    answer: str,
    provenance: list[ProvenanceEntry],
    *,
    repair_attempted: bool = False,
) -> PostCheckResult:
    """Verify every factual numeric value in ``answer`` against provenance.

    Pure; no arithmetic; no provenance added here. ``provenance`` must contain
    only successful, schema-validated results from registered tools called
    during the current run.
    """
    checked: list[ValueMatch] = []
    for raw, kind, unit, normalized in extract_numbers(answer):
        if kind == KIND_IDENTIFIER:
            normalized = raw
            source = _match_one(kind, normalized, None, provenance)
            checked.append(
                ValueMatch(
                    value=raw,
                    normalized=normalized,
                    kind=kind,
                    matched=source is not None,
                    unit=None,
                    source_pointer=source,
                    reason=None if source else "no_identifier_provenance",
                )
            )
            continue
        if kind == KIND_DATE:
            source = (
                _match_one(kind, normalized, None, provenance) if normalized else None
            )
            checked.append(
                ValueMatch(
                    value=raw,
                    normalized=normalized,
                    kind=kind,
                    matched=source is not None,
                    unit=None,
                    source_pointer=source,
                    reason=None
                    if source
                    else (
                        "invalid_date" if normalized is None else "no_date_provenance"
                    ),
                )
            )
            continue
        # numeric / percentage
        if normalized is None:
            checked.append(
                ValueMatch(
                    value=raw,
                    normalized=None,
                    kind=kind,
                    matched=False,
                    unit=unit,
                    source_pointer=None,
                    reason="ambiguous_format",
                )
            )
            continue
        source = _match_one(kind, normalized, unit, provenance)
        checked.append(
            ValueMatch(
                value=raw,
                normalized=normalized,
                kind=kind,
                matched=source is not None,
                unit=unit,
                source_pointer=source,
                reason=None if source else "no_provenance",
            )
        )
    unmatched = any(not c.matched for c in checked)
    return PostCheckResult(
        outcome=OUTCOME_UNSUPPORTED if unmatched else OUTCOME_PASSED,
        checked=tuple(checked),
        repair_attempted=repair_attempted,
    )
