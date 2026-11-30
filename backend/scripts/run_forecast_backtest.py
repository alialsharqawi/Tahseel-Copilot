from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from core.forecast import (
    BacktestResult,
    ForecastValidationError,
    PromiseInput,
    calculate_backtest,
)
from core.receivables import InvoiceInput, PaymentInput, ReceivablesValidationError


ROOT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE = ROOT_DIR / "data" / "demo" / "receivables.json"


class FixtureValidationError(ValueError):
    """Raised when the offline synthetic fixture cannot be mapped safely."""


def _parse_iso_date(value: object, label: str) -> date:
    if not isinstance(value, str):
        raise FixtureValidationError(f"{label} must be an ISO date string")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise FixtureValidationError(f"{label} must be a valid ISO date") from exc
    return parsed


def _parse_iso_datetime(value: object, label: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise FixtureValidationError(f"{label} must be an ISO datetime string or null")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise FixtureValidationError(
            f"{label} must be a valid ISO datetime"
        ) from exc
    return parsed


def _parse_money(value: object, label: str) -> Decimal:
    if not isinstance(value, str):
        raise FixtureValidationError(f"{label} must be a decimal string")
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise FixtureValidationError(f"{label} must be a valid Decimal") from exc
    if not parsed.is_finite():
        raise FixtureValidationError(f"{label} must be finite")
    if parsed.as_tuple().exponent < -2:
        raise FixtureValidationError(
            f"{label} must not have more than two fractional digits"
        )
    return parsed


def map_synthetic_fixture(
    fixture: dict[str, Any],
) -> tuple[list[InvoiceInput], list[PaymentInput], list[PromiseInput], date]:
    if not isinstance(fixture, dict):
        raise FixtureValidationError("Fixture root must be a JSON object")

    metadata = fixture.get("metadata")
    if not isinstance(metadata, dict):
        raise FixtureValidationError("Fixture metadata must be a JSON object")
    if metadata.get("synthetic") is not True:
        raise FixtureValidationError(
            "Refusing to run: metadata.synthetic must be true"
        )
    reference_date = _parse_iso_date(
        metadata.get("reference_date"),
        "metadata.reference_date",
    )

    raw_invoices = fixture.get("invoices")
    raw_payments = fixture.get("payments")
    raw_promises = fixture.get("promises_to_pay")
    if not isinstance(raw_invoices, list):
        raise FixtureValidationError("Fixture invoices must be a JSON array")
    if not isinstance(raw_payments, list):
        raise FixtureValidationError("Fixture payments must be a JSON array")
    if not isinstance(raw_promises, list):
        raise FixtureValidationError("Fixture promises_to_pay must be a JSON array")

    invoice_by_id: dict[str, dict[str, Any]] = {}
    invoices: list[InvoiceInput] = []
    seen_numbers: set[str] = set()
    for index, raw in enumerate(raw_invoices):
        label = f"invoices[{index}]"
        if not isinstance(raw, dict):
            raise FixtureValidationError(f"{label} must be a JSON object")
        invoice_id = raw.get("id")
        customer_id = raw.get("customer_id")
        invoice_number = raw.get("invoice_number")
        if not isinstance(invoice_id, str) or not invoice_id:
            raise FixtureValidationError(f"{label}.id must be a non-empty string")
        if not isinstance(customer_id, str) or not customer_id:
            raise FixtureValidationError(
                f"{label}.customer_id must be a non-empty string"
            )
        if not isinstance(invoice_number, str) or not invoice_number:
            raise FixtureValidationError(
                f"{label}.invoice_number must be a non-empty string"
            )
        if invoice_id in invoice_by_id:
            raise FixtureValidationError(f"Duplicate invoice id: {invoice_id}")
        if invoice_number in seen_numbers:
            raise FixtureValidationError(
                f"Duplicate invoice number: {invoice_number}"
            )
        seen_numbers.add(invoice_number)
        invoice_by_id[invoice_id] = raw

        invoice_date = _parse_iso_date(
            raw.get("invoice_date"),
            f"{label}.invoice_date",
        )
        due_date = _parse_iso_date(raw.get("due_date"), f"{label}.due_date")
        if due_date < invoice_date:
            raise FixtureValidationError(
                f"{label}.due_date cannot precede invoice_date"
            )
        amount = _parse_money(raw.get("amount"), f"{label}.amount")
        if amount <= 0:
            raise FixtureValidationError(f"{label}.amount must be greater than zero")
        status = raw.get("status")
        if status not in ("open", "paid", "disputed"):
            raise FixtureValidationError(
                f"{label}.status must be open, paid, or disputed"
            )
        invoices.append(
            InvoiceInput(
                customer_id=customer_id,
                invoice_number=invoice_number,
                invoice_date=invoice_date,
                due_date=due_date,
                amount=amount,
                status=status,
            )
        )

    payments: list[PaymentInput] = []
    for index, raw in enumerate(raw_payments):
        label = f"payments[{index}]"
        if not isinstance(raw, dict):
            raise FixtureValidationError(f"{label} must be a JSON object")
        invoice_id = raw.get("invoice_id")
        if not isinstance(invoice_id, str) or invoice_id not in invoice_by_id:
            raise FixtureValidationError(
                f"{label}.invoice_id references a missing invoice"
            )
        linked_invoice = invoice_by_id[invoice_id]
        customer_id = raw.get("customer_id")
        if customer_id != linked_invoice.get("customer_id"):
            raise FixtureValidationError(
                f"{label}.customer_id does not match linked invoice customer_id"
            )
        payment_date = _parse_iso_date(
            raw.get("payment_date"),
            f"{label}.payment_date",
        )
        amount = _parse_money(raw.get("amount"), f"{label}.amount")
        if amount <= 0:
            raise FixtureValidationError(f"{label}.amount must be greater than zero")
        payments.append(
            PaymentInput(
                customer_id=str(customer_id),
                invoice_number=str(linked_invoice["invoice_number"]),
                payment_date=payment_date,
                amount=amount,
            )
        )

    promises: list[PromiseInput] = []
    for index, raw in enumerate(raw_promises):
        label = f"promises_to_pay[{index}]"
        if not isinstance(raw, dict):
            raise FixtureValidationError(f"{label} must be a JSON object")
        invoice_id = raw.get("invoice_id")
        if not isinstance(invoice_id, str) or invoice_id not in invoice_by_id:
            raise FixtureValidationError(
                f"{label}.invoice_id references a missing invoice"
            )
        linked_invoice = invoice_by_id[invoice_id]
        customer_id = raw.get("customer_id")
        if customer_id != linked_invoice.get("customer_id"):
            raise FixtureValidationError(
                f"{label}.customer_id does not match linked invoice customer_id"
            )
        promise_date = _parse_iso_date(
            raw.get("promise_date"),
            f"{label}.promise_date",
        )
        promised_amount = _parse_money(
            raw.get("promised_amount"),
            f"{label}.promised_amount",
        )
        if promised_amount <= 0:
            raise FixtureValidationError(
                f"{label}.promised_amount must be greater than zero"
            )
        status = raw.get("status")
        if status not in ("pending", "kept", "broken"):
            raise FixtureValidationError(
                f"{label}.status must be pending, kept, or broken"
            )
        resolved_at = _parse_iso_datetime(
            raw.get("resolved_at"),
            f"{label}.resolved_at",
        )
        promises.append(
            PromiseInput(
                customer_id=str(customer_id),
                invoice_number=str(linked_invoice["invoice_number"]),
                promised_amount=promised_amount,
                promise_date=promise_date,
                status=status,
                resolved_at=resolved_at.date() if resolved_at is not None else None,
            )
        )

    return invoices, payments, promises, reference_date


def load_synthetic_fixture(
    fixture_path: Path,
) -> tuple[list[InvoiceInput], list[PaymentInput], list[PromiseInput], date]:
    if not fixture_path.is_file():
        raise FixtureValidationError(f"Fixture file not found: {fixture_path}")
    try:
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise FixtureValidationError("Fixture is not valid JSON") from exc
    if not isinstance(fixture, dict):
        raise FixtureValidationError("Fixture root must be a JSON object")
    return map_synthetic_fixture(fixture)


def format_decimal(value: Decimal | None) -> str:
    return "N/A" if value is None else format(value, "f")


def format_backtest_summary(result: BacktestResult) -> str:
    span_start = (
        result.invoice_span_start.isoformat()
        if result.invoice_span_start is not None
        else "N/A"
    )
    span_end = (
        result.invoice_span_end.isoformat()
        if result.invoice_span_end is not None
        else "N/A"
    )
    evaluation_boundary = (
        result.evaluation_boundary.isoformat()
        if result.evaluation_boundary is not None
        else "N/A"
    )
    lines = [
        "No-promise baseline: promise data is excluded from historical backtests.",
        "These results do not validate the full D46 forecast.",
        "Synthetic-only pipeline evidence; not real-world predictive accuracy.",
        f"Invoice span: {span_start} to {span_end}",
        f"Evaluation boundary: {evaluation_boundary}",
    ]
    for horizon in result.horizons:
        lines.extend(
            [
                f"{horizon.horizon_days}-day horizon:",
                f"  Origin count: {len(horizon.forecast_origins)}",
                f"  MAE: {format_decimal(horizon.mae)}",
                f"  WAPE: {format_decimal(horizon.wape)}",
                f"  Interval coverage: {format_decimal(horizon.interval_coverage)}",
            ]
        )
    return "\n".join(lines)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the T-017 offline synthetic forecast backtest."
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=DEFAULT_FIXTURE,
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    try:
        invoices, payments, _promises, available_through = load_synthetic_fixture(
            args.fixture
        )
        result = calculate_backtest(
            invoices=invoices,
            payments=payments,
            promises=(),
            available_through=available_through,
        )
    except (FixtureValidationError, ForecastValidationError, ReceivablesValidationError) as exc:
        print(f"Fixture validation failed: {exc}")
        return 1
    print(format_backtest_summary(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
