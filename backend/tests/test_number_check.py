from __future__ import annotations

from services.number_check import (
    KIND_DATE,
    KIND_IDENTIFIER,
    KIND_NUMBER,
    KIND_PERCENTAGE,
    OUTCOME_PASSED,
    OUTCOME_UNSUPPORTED,
    extract_numbers,
    post_check,
    provenance_from_result,
)


def _prov(output, schema=None, tool_call_id="call-1", tool_name="fake_lookup"):
    return provenance_from_result(
        tool_call_id=tool_call_id,
        tool_name=tool_name,
        output=output,
        output_schema=schema,
    )


# ---------- extraction ----------


def test_extracts_amounts_counts_percentages_durations() -> None:
    values = extract_numbers("420000.00 EGP, 3 customers, 52.3%, 52 days, -1.5")
    kinds = [v[1] for v in values]
    assert KIND_NUMBER in kinds and KIND_PERCENTAGE in kinds
    assert len(values) >= 5


def test_ignores_only_markdown_list_numbering() -> None:
    text = "1. item\n2. item\nThere are 3 customers."
    nums = extract_numbers(text)
    assert [n[0] for n in nums if n[1] == KIND_NUMBER] == ["3"]


def test_citations_and_prose_numbers_are_not_exempt() -> None:
    nums = extract_numbers("Per SD-003 section 4, the limit is 30000.")
    kinds = [n[1] for n in nums]
    assert KIND_NUMBER in kinds  # 30000 checked
    # SD-003 is an identifier; its digits are not a numeric quantity
    assert any(n[1] == KIND_IDENTIFIER and n[0] == "SD-003" for n in nums)
    assert not any(n[1] == KIND_NUMBER and n[0] == "003" for n in nums)


def test_typed_iso_date_is_one_whole_value_not_split() -> None:
    nums = extract_numbers("Due 2026-12-01.")
    dates = [n for n in nums if n[1] == KIND_DATE]
    assert len(dates) == 1 and dates[0][0] == "2026-12-01"
    assert not any(n[1] == KIND_NUMBER and n[0] in {"2026", "12", "01"} for n in nums)


def test_ids_and_versions_are_indivisible_exact_strings() -> None:
    nums = extract_numbers(
        "CUS-001 INV-2024-001 SD-003 CUS-٠٠١ CUS-۰۰۱ version 1.2.3 v2.0.1"
    )
    ids = {n[0] for n in nums if n[1] == KIND_IDENTIFIER}
    assert {
        "CUS-001",
        "INV-2024-001",
        "SD-003",
        "CUS-٠٠١",
        "CUS-۰۰۱",
        "1.2.3",
        "v2.0.1",
    } <= ids
    # digits inside identifiers never become numeric quantities
    assert not any(n[1] in {KIND_NUMBER, KIND_PERCENTAGE} for n in nums)


def test_ambiguous_grouping_not_split_or_guessed() -> None:
    # Standard Western comma-thousands grouping (1,234 / 1,234.56 / 50,000) is normalized.
    grouped = extract_numbers("1,234 customers")
    assert len([n for n in grouped if n[1] == KIND_NUMBER]) == 1
    grouped_token = next(n for n in grouped if n[1] == KIND_NUMBER)
    assert grouped_token[0] == "1,234" and grouped_token[3] == "1234"

    # European / non-standard comma decimals remain ambiguous and are not guessed.
    ambiguous = extract_numbers("1.234,56 customers")
    assert len([n for n in ambiguous if n[1] == KIND_NUMBER]) == 1
    token = next(n for n in ambiguous if n[1] == KIND_NUMBER)
    assert token[0] == "1.234,56" and token[3] is None


def test_number_words_and_range_endpoints_cannot_bypass_provenance() -> None:
    word_result = post_check("There are three customers.", [])
    assert not word_result.passed
    assert word_result.checked[0].value == "three"

    provenance = _prov({"count": 5})
    range_result = post_check("There are 5-7 customers.", provenance)
    assert not range_result.passed
    assert [value.value for value in range_result.checked] == ["5", "7"]

    arabic_result = post_check("يوجد ثلاثة عملاء.", [])
    assert not arabic_result.passed


def test_non_iso_date_is_checked_as_one_value_not_split() -> None:
    provenance = _prov({"month": 12, "day": 31, "year": 2026})
    result = post_check("Due 12/31/2026.", provenance)
    assert not result.passed
    assert len(result.checked) == 1
    assert result.checked[0].kind == KIND_DATE


# ---------- matching ----------


def test_exact_value_match_no_rounding_no_tolerance() -> None:
    prov = _prov({"overdue": "420000.00", "currency": "EGP"})
    assert post_check("Overdue is 420000.00.", prov).passed
    assert not post_check("Overdue is 420000.01.", prov).passed


def test_exact_compare_420000_vs_420000_00() -> None:
    prov = _prov({"overdue": "420000.00"})
    assert post_check("Overdue is 420000.", prov).passed  # same numeric value


def test_units_preserved_no_unit_conversion() -> None:
    prov = _prov(
        {"amount": "100.00", "unit": "EGP"},
        {"properties": {"amount": {"type": "string"}, "unit": {"type": "string"}}},
    )
    assert not post_check("100.00 USD.", prov).passed  # no unit conversion
    assert not post_check("100.00 EGP.", prov).passed  # sibling currency not inferred
    assert not post_check("100.00 kg.", prov).passed  # unknown unit is not unitless
    assert post_check("100.00.", prov).passed  # unitless claim matches value
    schema_unit_prov = _prov(
        {"amount": 100},
        {"properties": {"amount": {"type": "number", "unit": "EGP"}}},
    )
    assert not post_check("100.", schema_unit_prov).passed
    assert post_check("100 EGP.", schema_unit_prov).passed
    assert not post_check("100 kg.", schema_unit_prov).passed


def test_percentage_preserved_against_percentage_source() -> None:
    prov = _prov({"overdue_ratio": "69.3%"})
    assert post_check("Overdue ratio is 69.3%.", prov).passed
    # no unit conversion: 69.3% != 0.693 != 69.3 plain
    assert not post_check("Overdue ratio is 0.693.", prov).passed


def test_no_arithmetic_derived_values_not_invented() -> None:
    prov = _prov({"a": 100, "b": 200})
    assert not post_check("Total is 300.", prov).passed  # derived must come from a tool


def test_standard_comma_grouping_matches_while_ambiguous_comma_decimal_fails() -> None:
    prov = _prov({"count": 1234, "total": "1250000.00", "partial": "1234.56"})
    assert post_check("1,234 customers.", prov).passed
    assert post_check("1,234.56.", prov).passed
    assert post_check("1,250,000.00.", prov).passed

    ambiguous = post_check("1.234,56.", prov)
    assert not ambiguous.passed
    assert ambiguous.checked[0].reason == "ambiguous_format"

    ambiguous_short = post_check("12,34.", _prov({"count": 1234}))
    assert not ambiguous_short.passed
    assert ambiguous_short.checked[0].reason == "ambiguous_format"


def test_ambiguous_value_can_be_restated_canonical_on_repair() -> None:
    prov = _prov({"amount": "1234.56"})
    assert not post_check("1.234,56.", prov).passed
    assert post_check("1234.56.", prov, repair_attempted=True).passed


def test_dates_match_whole_typed_value_iso() -> None:
    prov = _prov({"due_date": "2026-12-01"})
    assert post_check("Due 2026-12-01.", prov).passed
    assert not post_check("Due 2026-12-02.", prov).passed
    assert not post_check("Due 2026-12-1.", prov).passed  # whole value; no partial


def test_identifier_matched_exactly_against_identifier_field() -> None:
    schema = {
        "type": "object",
        "properties": {
            "customer_id": {"type": "string"},
            "version": {"type": "string"},
            "name": {"type": "string"},
        },
    }
    prov = _prov({"customer_id": "CUS-001", "version": "1.2.3", "name": "x"}, schema)
    assert post_check("Customer CUS-001 version 1.2.3.", prov).passed
    assert not post_check("Customer CUS-002.", prov).passed
    assert not post_check("Customer CUS-001 version 1.2.4.", prov).passed
    arabic_id_prov = _prov({"customer_id": "CUS-٠٠١"}, schema)
    assert post_check("Customer CUS-٠٠١.", arabic_id_prov).passed
    assert not post_check("Customer CUS-001.", arabic_id_prov).passed


def test_identifier_in_prose_fields_is_not_identifier_provenance() -> None:
    schema = {
        "type": "object",
        "properties": {
            "note": {"type": "string"},
            "description": {"type": "string"},
        },
    }
    prov = _prov(
        {
            "note": "Customer CUS-001 was mentioned.",
            "description": "Version 1.2.3 appears in this prose.",
        },
        schema,
    )
    assert not post_check("Customer CUS-001.", prov).passed
    assert not post_check("Version 1.2.3.", prov).passed


def test_identifier_digits_never_substantiate_number() -> None:
    prov = _prov({"customer_id": "CUS-001"})
    assert not post_check("The customer has outstanding 1.", prov).passed
    assert not post_check("The customer has outstanding 001.", prov).passed
    numeric_id_prov = _prov({"customer_id": "001"})
    assert not post_check("The customer has outstanding 1.", numeric_id_prov).passed


def test_integer_identifier_field_never_substantiates_quantity() -> None:
    identifier_fields = (
        "customer_id",
        "invoice_number",
        "customer_number",
        "invoice_no",
        "sku",
    )
    for field in identifier_fields:
        schema = {
            "type": "object",
            "properties": {field: {"type": "integer"}},
            "required": [field],
        }
        provenance = _prov({field: 123}, schema)
        assert any(
            entry.kind == KIND_IDENTIFIER and entry.normalized == "123"
            for entry in provenance
        )
        assert not post_check("There are 123 invoices.", provenance).passed


def test_user_prompt_conversation_model_knowledge_tool_error_not_provenance() -> None:
    # empty provenance: no successful registered-tool results this run
    result = post_check("Outstanding is 420000.00.", [])
    assert not result.passed


def test_provenance_only_from_successful_schema_valid_registered_tools() -> None:
    # provenance builder is only invoked by orchestrator for provenance-eligible
    # outputs; raw strings not in schema-validated results are excluded.
    prov = _prov({"outstanding": 420000})
    assert prov and prov[0].source_pointer.tool_name == "fake_lookup"
    assert prov[0].source_pointer.result_ref == "/outstanding"


def test_no_numbers_in_answer_passes() -> None:
    assert post_check("No numeric claims here.", []).outcome == OUTCOME_PASSED


def test_persistable_omits_value_text() -> None:
    prov = _prov({"outstanding": 420000})
    result = post_check("Outstanding is 420000.", prov)
    blob = repr(result.persistable())
    assert result.outcome == OUTCOME_PASSED
    assert "420000" not in blob  # no raw extracted value persisted
    assert "no_provenance" not in blob


def test_unmatched_persistable_omits_value_text() -> None:
    result = post_check("Secret outstanding is 999999.", [])
    blob = repr(result.persistable())
    assert result.outcome == OUTCOME_UNSUPPORTED
    assert "999999" not in blob


# ---- scoped correction A: strict complete ISO date-time validation ----


def test_valid_iso_datetime_matched_whole() -> None:
    prov = _prov({"when": "2026-12-01T01:02:03"})
    assert post_check("At 2026-12-01T01:02:03.", prov).passed
    # one whole typed value; never split year/month/day/time into numbers
    assert not any(
        c.kind == KIND_NUMBER
        for c in post_check("At 2026-12-01T01:02:03.", prov).checked
    )


def test_valid_timezone_forms_preserved_no_conversion() -> None:
    for ts in [
        "2026-12-01T01:02:03Z",
        "2026-12-01T01:02:03+00:00",
        "2026-12-01T01:02:03+05:30",
        "2026-12-01T01:02:03-05:00",
        "2026-12-01T01:02:03+0000",
        "2026-12-01T01:02Z",
    ]:
        prov = _prov({"when": ts})
        assert post_check(f"At {ts}.", prov).passed, ts
        # no timezone conversion; whole value preserved
        date_entries = [p for p in prov if p.kind == KIND_DATE]
        assert date_entries and date_entries[0].normalized == ts


def test_invalid_time_rejected_not_provenance() -> None:
    for ts in [
        "2026-12-01T25:90:00",  # invalid hour + minute (e.g. 25:90:00)
        "2026-12-01T25:00:00",
        "2026-12-01T01:90:00",
        "2026-12-01T01:02:99",  # invalid seconds
        "2026-12-01T24:00:00",
    ]:
        nums = extract_numbers(f"At {ts}.")
        dates = [n for n in nums if n[1] == KIND_DATE]
        assert len(dates) == 1 and dates[0][3] is None, ts  # malformed -> unmatched
        prov = _prov({"when": ts})
        assert not any(p.kind == KIND_DATE for p in prov), ts
        assert not post_check(f"At {ts}.", prov).passed, ts


def test_invalid_timezone_offset_rejected_not_provenance() -> None:
    for ts in [
        "2026-12-01T01:02:03+25:99",
        "2026-12-01T01:02:03+24:00",
        "2026-12-01T01:02:03+05:99",
        "2026-12-01T01:02:03+05:60",
        "2026-12-01T01:02:03-99:99",
        "2026-12-01T01:02:03+9900",
    ]:
        prov = _prov({"when": ts})
        assert not any(p.kind == KIND_DATE for p in prov), ts
        assert not post_check(f"At {ts}.", prov).passed, ts


# ---- scoped correction B: strict schema-controlled locale grouping ----

_LOCALE_SCHEMA_OBJECT = {"type": "object"}


def _provenance_with_locale(token: str, locale: str):
    schema = {"type": "string", "locale": locale}
    return _prov(
        {"amount": token}, {"type": "object", "properties": {"amount": schema}}
    )


def test_western_locale_grouping_positive_and_negative() -> None:
    # valid comma thousands + optional dot decimal (schema-established)
    prov = _provenance_with_locale("1,234.56", "en-us")
    assert any(p.normalized == "1234.56" for p in prov)
    prov = _provenance_with_locale("1,234", "en-us")
    assert any(p.normalized == "1234" for p in prov)
    prov = _provenance_with_locale("1234.56", "en-us")
    assert any(p.normalized == "1234.56" for p in prov)
    # malformed grouping rejected; no guessing
    for bad in ["12,34.56", "1,,234", "1,2345", "1,23", "1,234,56"]:
        prov = _provenance_with_locale(bad, "en-us")
        assert not any(p.kind == KIND_NUMBER for p in prov), bad


def test_european_locale_grouping_positive_and_negative() -> None:
    # valid dot thousands + optional comma decimal (schema-established)
    prov = _provenance_with_locale("1.234,56", "de")
    assert any(p.normalized == "1234.56" for p in prov)
    prov = _provenance_with_locale("1234,56", "de")
    assert any(p.normalized == "1234.56" for p in prov)
    # malformed grouping rejected; no guessing
    for bad in ["12.34,56", "1..234,56", "1.234.56"]:
        prov = _provenance_with_locale(bad, "de")
        assert not any(p.kind == KIND_NUMBER for p in prov), bad


def test_grouping_normalization_only_with_schema_locale() -> None:
    # Standard Western comma-thousands grouping is accepted directly.
    assert post_check("1,234.", _prov({"amount": 1234})).passed
    # Without schema-established locale, European `1.234,56` stays ambiguous.
    assert not post_check("1.234,56.", _prov({"amount": "1234.56"})).passed
    assert not any(p.kind == KIND_NUMBER for p in _prov({"amount": "1.234,56"}))


def test_arabic_indic_digits_are_not_implicitly_normalized() -> None:
    western_provenance = _prov({"count": 123})
    assert not post_check("١٢٣ customers.", western_provenance).passed
    assert not post_check("۱۲۳ customers.", western_provenance).passed

    arabic_provenance = _prov({"count": "١٢٣"})
    assert not post_check("123 customers.", arabic_provenance).passed
    assert not post_check("١٢٣ customers.", arabic_provenance).passed

    extracted_date = extract_numbers("Due ٢٠٢٦-١٢-٠١.")
    dates = [value for value in extracted_date if value[1] == KIND_DATE]
    assert len(dates) == 1
    assert dates[0][3] is None


# ---- scoped correction C: unit declared on the amount property itself ----


def test_unit_on_amount_property_schema_conflict_and_unitless() -> None:
    schema = {
        "type": "object",
        "properties": {"amount": {"type": "string", "unit": "EGP"}},
    }
    prov = _prov({"amount": "100.00"}, schema)
    amount_entries = [
        p for p in prov if p.kind == KIND_NUMBER and p.normalized == "100"
    ]
    assert amount_entries and amount_entries[0].unit == "egp"  # unit on `amount` itself
    # explicit conflicting unit claim rejected; no unit conversion
    assert not post_check("100.00 USD.", prov).passed
    # matching explicit unit accepted
    assert post_check("100.00 EGP.", prov).passed
    # A claim must preserve the unit declared on its source field.
    assert not post_check("100.00.", prov).passed


def test_unrecognized_kg_unit_is_rejected_against_amount_schema_unit() -> None:
    schema = {
        "type": "object",
        "properties": {"amount": {"type": "number", "unit": "EGP"}},
    }
    provenance = _prov({"amount": 100}, schema)

    result = post_check("The amount is 100 kg.", provenance)

    assert not result.passed
    assert result.unmatched_count == 1
    assert result.checked[0].unit == "kg"
    assert not result.checked[0].matched
