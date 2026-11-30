from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from scripts.run_forecast_backtest import (
    FixtureValidationError,
    format_backtest_summary,
    load_synthetic_fixture,
    map_synthetic_fixture,
)


def _fixture() -> dict[str, object]:
    return {
        "metadata": {
            "synthetic": True,
            "reference_date": "2026-12-15",
        },
        "invoices": [
            {
                "id": "invoice-1",
                "customer_id": "customer-1",
                "invoice_number": "INV-001",
                "invoice_date": "2026-01-01",
                "due_date": "2026-01-31",
                "amount": "100.00",
                "status": "open",
            }
        ],
        "payments": [
            {
                "invoice_id": "invoice-1",
                "customer_id": "customer-1",
                "payment_date": "2026-02-05",
                "amount": "40.00",
            }
        ],
        "promises_to_pay": [
            {
                "invoice_id": "invoice-1",
                "customer_id": "customer-1",
                "promise_date": "2026-12-16",
                "promised_amount": "60.00",
                "status": "pending",
                "resolved_at": None,
            }
        ],
    }


def test_fixture_mapping_links_records_through_invoice_id() -> None:
    invoices, payments, promises, reference_date = map_synthetic_fixture(_fixture())

    assert reference_date == date(2026, 12, 15)
    assert len(invoices) == 1
    assert invoices[0].customer_id == "customer-1"
    assert invoices[0].invoice_number == "INV-001"
    assert payments[0].customer_id == "customer-1"
    assert payments[0].invoice_number == "INV-001"
    assert payments[0].payment_date == date(2026, 2, 5)
    assert payments[0].amount == Decimal("40.00")
    assert promises[0].invoice_number == "INV-001"
    assert promises[0].resolved_at is None


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"synthetic": False, "reference_date": "2026-12-15"},
        {"synthetic": "true", "reference_date": "2026-12-15"},
    ],
)
def test_fixture_mapping_rejects_missing_or_false_synthetic_flag(
    metadata: dict[str, object],
) -> None:
    fixture = _fixture()
    fixture["metadata"] = metadata

    with pytest.raises(FixtureValidationError, match="metadata.synthetic"):
        map_synthetic_fixture(fixture)


def test_fixture_mapping_rejects_missing_invoice_reference() -> None:
    fixture = _fixture()
    fixture["payments"] = [
        {
            "invoice_id": "missing-invoice",
            "customer_id": "customer-1",
            "payment_date": "2026-02-05",
            "amount": "40.00",
        }
    ]

    with pytest.raises(
        FixtureValidationError,
        match="missing invoice",
    ):
        map_synthetic_fixture(fixture)


def test_fixture_mapping_rejects_customer_mismatch() -> None:
    fixture = _fixture()
    fixture["payments"] = [
        {
            "invoice_id": "invoice-1",
            "customer_id": "customer-2",
            "payment_date": "2026-02-05",
            "amount": "40.00",
        }
    ]

    with pytest.raises(
        FixtureValidationError,
        match="does not match linked invoice",
    ):
        map_synthetic_fixture(fixture)


@pytest.mark.parametrize("kind", ["missing", "mismatch"])
def test_fixture_mapping_rejects_invalid_promise_reference(kind: str) -> None:
    fixture = _fixture()
    promises = fixture["promises_to_pay"]
    assert isinstance(promises, list)
    promises[0]["invoice_id"] = "missing-invoice" if kind == "missing" else "invoice-1"
    promises[0]["customer_id"] = "customer-1" if kind == "missing" else "customer-2"

    with pytest.raises(
        FixtureValidationError, match="missing invoice|does not match linked invoice"
    ):
        map_synthetic_fixture(fixture)


def test_resolved_promise_datetime_is_parsed_safely() -> None:
    fixture = _fixture()
    fixture["promises_to_pay"] = [
        {
            "invoice_id": "invoice-1",
            "customer_id": "customer-1",
            "promise_date": "2026-02-01",
            "promised_amount": "60.00",
            "status": "kept",
            "resolved_at": "2026-02-03T10:30:00+00:00",
        }
    ]

    _, _, promises, _ = map_synthetic_fixture(fixture)

    assert (
        promises[0].resolved_at
        == datetime(
            2026,
            2,
            3,
            tzinfo=None,
        ).date()
    )


def test_resolved_promise_naive_datetime_is_accepted_and_mapped_to_date() -> None:
    fixture = _fixture()
    fixture["promises_to_pay"] = [
        {
            "invoice_id": "invoice-1",
            "customer_id": "customer-1",
            "promise_date": "2026-02-01",
            "promised_amount": "60.00",
            "status": "kept",
            "resolved_at": "2026-02-03T10:30:00",
        }
    ]

    _, _, promises, _ = map_synthetic_fixture(fixture)

    assert promises[0].resolved_at == date(2026, 2, 3)


def test_load_synthetic_fixture_reads_real_reference_date(tmp_path: Path) -> None:
    fixture_path = tmp_path / "receivables.json"
    fixture_path.write_text(
        json.dumps(_fixture()),
        encoding="utf-8",
    )

    _, _, _, reference_date = load_synthetic_fixture(fixture_path)

    assert reference_date == date(2026, 12, 15)


def test_backtest_summary_labels_synthetic_pipeline_evidence() -> None:
    from core.forecast import (
        BacktestHorizonResult,
        BacktestResult,
    )

    summary = format_backtest_summary(
        BacktestResult(
            invoice_span_start=date(2026, 1, 1),
            invoice_span_end=date(2026, 12, 31),
            evaluation_boundary=date(2026, 10, 2),
            horizons=(
                BacktestHorizonResult(7, None, None, None, ()),
                BacktestHorizonResult(30, None, None, None, ()),
            ),
        )
    )

    assert "No-promise baseline" in summary
    assert "promise data is excluded" in summary
    assert "do not validate the full D46 forecast" in summary
    assert "Synthetic-only pipeline evidence" in summary
    assert "not real-world predictive accuracy" in summary
    assert "7-day horizon" in summary
    assert "30-day horizon" in summary
