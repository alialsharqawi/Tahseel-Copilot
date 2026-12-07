from __future__ import annotations

from collections import Counter, defaultdict
import json
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from core.priority import choose_suggested_action
from core.receivables import InvoiceInput, PaymentInput, calculate_receivables
from core.risk import PromiseInput, calculate_risk
from scripts.generate_synthetic_data import (
    DEFAULT_REFERENCE_DATE,
    DEFAULT_SEED,
    DEFAULT_TENANT_ID,
    generate_synthetic_data,
    validate_synthetic_data,
)


ROOT_DIR = Path(__file__).resolve().parents[2]
FIXTURE_PATH = ROOT_DIR / "data" / "demo" / "receivables.json"


def test_default_fixture_has_expected_records_and_distributions() -> None:
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    assert fixture["metadata"]["synthetic"] is True
    assert fixture["metadata"]["seed"] == DEFAULT_SEED
    assert fixture["metadata"]["reference_date"] == DEFAULT_REFERENCE_DATE.isoformat()
    assert len(fixture["customers"]) == 120
    assert len(fixture["invoices"]) == 1500
    assert len(fixture["promises_to_pay"]) == 30

    archetypes = {customer["archetype"] for customer in fixture["customers"]}
    assert archetypes == {"reliable", "late", "chronic_late"}
    assert (
        sum(customer["archetype"] == "reliable" for customer in fixture["customers"])
        == 72
    )
    assert (
        sum(customer["archetype"] == "late" for customer in fixture["customers"]) == 30
    )
    assert (
        sum(
            customer["archetype"] == "chronic_late" for customer in fixture["customers"]
        )
        == 18
    )

    # Organic lifecycle statuses (replacing the old uniform year-wide shuffle that
    # left ~62% of open invoices >90 days overdue and clamped 2,500 payments).
    invoice_statuses = {
        status: sum(invoice["status"] == status for invoice in fixture["invoices"])
        for status in ("open", "paid", "disputed")
    }
    assert sum(invoice_statuses.values()) == 1500
    assert 1000 <= invoice_statuses["paid"] <= 1300
    assert 200 <= invoice_statuses["open"] <= 400
    assert 25 <= invoice_statuses["disputed"] <= 100

    partially_paid_open = [
        invoice
        for invoice in fixture["invoices"]
        if invoice["status"] == "open" and Decimal(invoice["paid_amount"]) > 0
    ]
    assert len(partially_paid_open) >= 20

    # Natural payment counts without clamping future payments onto reference_date.
    assert len(fixture["payments"]) > invoice_statuses["paid"]
    assert 1400 <= len(fixture["payments"]) <= 2400

    # Promise mix includes enough active pending promises on eligible regular
    # accounts so the collection queue surfaces genuine WAIT recommendations.
    promise_statuses = {
        status: sum(
            promise["status"] == status for promise in fixture["promises_to_pay"]
        )
        for status in ("pending", "kept", "broken")
    }
    assert promise_statuses == {"pending": 8, "kept": 12, "broken": 10}

    strategic_count = sum(
        customer["tier"] == "strategic" for customer in fixture["customers"]
    )
    assert strategic_count == 24


def test_relationships_payment_totals_and_statuses_are_consistent() -> None:
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    validate_synthetic_data(fixture)

    customer_ids = {customer["id"] for customer in fixture["customers"]}
    invoice_ids = {invoice["id"] for invoice in fixture["invoices"]}
    payment_totals = {invoice_id: Decimal("0.00") for invoice_id in invoice_ids}

    for payment in fixture["payments"]:
        assert payment["customer_id"] in customer_ids
        assert payment["invoice_id"] in invoice_ids
        payment_totals[payment["invoice_id"]] += Decimal(payment["amount"])

    for invoice in fixture["invoices"]:
        assert payment_totals[invoice["id"]] == Decimal(invoice["paid_amount"])
        amount = Decimal(invoice["amount"])
        paid = payment_totals[invoice["id"]]
        if invoice["status"] == "paid":
            assert paid == amount
        else:
            assert paid < amount
        if invoice["status"] == "disputed":
            assert invoice["dispute_reason"]
            assert invoice["disputed_by"]

    for promise in fixture["promises_to_pay"]:
        assert promise["customer_id"] in customer_ids
        assert promise["invoice_id"] in invoice_ids
        assert promise["status"] in ("pending", "kept", "broken")


def test_generator_is_reproducible_for_default_inputs() -> None:
    first = generate_synthetic_data(
        seed=DEFAULT_SEED,
        reference_date=DEFAULT_REFERENCE_DATE,
        tenant_id=DEFAULT_TENANT_ID,
    )
    second = generate_synthetic_data(
        seed=DEFAULT_SEED,
        reference_date=DEFAULT_REFERENCE_DATE,
        tenant_id=DEFAULT_TENANT_ID,
    )

    assert first == second


def test_validator_accepts_same_day_due_date() -> None:
    fixture = generate_synthetic_data()
    invoice = fixture["invoices"][0]
    invoice["due_date"] = invoice["invoice_date"]

    validate_synthetic_data(fixture)


def test_validator_rejects_due_date_before_invoice_date() -> None:
    fixture = generate_synthetic_data()
    invoice = fixture["invoices"][0]
    invoice_date = date.fromisoformat(invoice["invoice_date"])
    invoice["due_date"] = (invoice_date - timedelta(days=1)).isoformat()

    with pytest.raises(
        ValueError,
        match="cannot precede its invoice date",
    ):
        validate_synthetic_data(fixture)


def test_seed_reference_date_and_tenant_id_are_configurable() -> None:
    first = generate_synthetic_data(
        seed=17,
        reference_date=DEFAULT_REFERENCE_DATE,
        tenant_id=uuid.UUID("22222222-2222-4222-8222-222222222222"),
    )
    second = generate_synthetic_data(
        seed=18,
        reference_date=DEFAULT_REFERENCE_DATE,
        tenant_id=uuid.UUID("22222222-2222-4222-8222-222222222222"),
    )

    assert len(first["customers"]) == 120
    assert first["metadata"]["tenant_id"] == "22222222-2222-4222-8222-222222222222"
    assert first["invoices"] != second["invoices"]


def test_validator_rejects_kept_promise_without_payment_by_grace_date() -> None:
    fixture = generate_synthetic_data()
    broken_promise = next(
        promise
        for promise in fixture["promises_to_pay"]
        if promise["status"] == "broken"
    )
    broken_promise["status"] = "kept"

    with pytest.raises(ValueError, match="timely payment evidence"):
        validate_synthetic_data(fixture)


def test_invoice_dates_cover_twelve_months_with_seasonal_distribution() -> None:
    fixture = generate_synthetic_data()
    invoices = fixture["invoices"]

    monthly_counts = {}
    for invoice in invoices:
        month = invoice["invoice_date"][:7]
        monthly_counts[month] = monthly_counts.get(month, 0) + 1

    # The generated history should cover 12 months.
    assert len(monthly_counts) == 13
    assert min(monthly_counts.values()) > 0

    # Seasonal weighting should create different monthly invoice counts.
    assert max(monthly_counts.values()) - min(monthly_counts.values()) >= 30


def test_import_sample_contains_messy_data_examples() -> None:
    import csv

    sample_path = ROOT_DIR / "data" / "demo" / "receivables_import_sample.csv"

    with sample_path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert len(rows) == 7

    invoice_numbers = [row["invoice_number"] for row in rows]
    assert len(invoice_numbers) > len(set(invoice_numbers))

    assert any(not row["phone"] for row in rows)
    assert any(not row["email"] for row in rows)

    dates = {row["invoice_date"] for row in rows}
    assert len(dates) > 1

    amounts = {row["amount"] for row in rows}
    assert any("EGP" in amount for amount in amounts)
    assert any("," in amount for amount in amounts)


def test_default_fixture_has_no_future_records_or_reference_date_payment_pileup() -> (
    None
):
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    ref_date = date.fromisoformat(fixture["metadata"]["reference_date"])

    assert all(
        date.fromisoformat(inv["invoice_date"]) <= ref_date
        for inv in fixture["invoices"]
    )
    assert all(
        date.fromisoformat(pay["payment_date"]) <= ref_date
        for pay in fixture["payments"]
    )
    assert all(
        datetime.fromisoformat(prom["created_at"]).date() <= ref_date
        and datetime.fromisoformat(prom["created_at"]).date()
        < date.fromisoformat(prom["promise_date"])
        for prom in fixture["promises_to_pay"]
    )
    assert all(
        datetime.fromisoformat(prom["resolved_at"]).date() <= ref_date
        for prom in fixture["promises_to_pay"]
        if prom["resolved_at"] is not None
    )
    assert all(
        date.fromisoformat(prom["promise_date"]) <= ref_date
        for prom in fixture["promises_to_pay"]
        if prom["status"] != "pending"
    )

    payments_by_day = Counter(pay["payment_date"] for pay in fixture["payments"])
    total_payments = len(fixture["payments"])
    assert max(payments_by_day.values()) <= total_payments * 0.02
    assert payments_by_day.get(ref_date.isoformat(), 0) <= total_payments * 0.02


def test_default_fixture_has_realistic_aging_adbt_and_diverse_queue_actions() -> None:
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    ref_date = date.fromisoformat(fixture["metadata"]["reference_date"])
    customers = {customer["id"]: customer for customer in fixture["customers"]}
    invoices_by_id = {invoice["id"]: invoice for invoice in fixture["invoices"]}

    invoice_inputs = [
        InvoiceInput(
            customer_id=inv["customer_id"],
            invoice_number=inv["invoice_number"],
            invoice_date=date.fromisoformat(inv["invoice_date"]),
            due_date=date.fromisoformat(inv["due_date"]),
            amount=Decimal(inv["amount"]),
            status=inv["status"],
        )
        for inv in fixture["invoices"]
    ]
    payment_inputs = [
        PaymentInput(
            customer_id=pay["customer_id"],
            invoice_number=invoices_by_id[pay["invoice_id"]]["invoice_number"],
            payment_date=date.fromisoformat(pay["payment_date"]),
            amount=Decimal(pay["amount"]),
        )
        for pay in fixture["payments"]
    ]

    result = calculate_receivables(
        invoices=invoice_inputs,
        payments=payment_inputs,
        report_date=ref_date,
        period_start=ref_date - timedelta(days=364),
        period_end=ref_date,
        opening_ar=Decimal("0"),
    )

    # Realistic decreasing aging curve (Current > 1-30 > 31-60 > 61-90 > Over 90)
    # and positive ADBT (no mass early-payment clamping distortion).
    buckets = result.aging.buckets
    assert buckets["Current"] > buckets["1-30"] > buckets["31-60"] > buckets["61-90"]
    assert buckets["61-90"] > buckets["Over 90"] > Decimal("0")
    assert result.adbt is not None and result.adbt > Decimal("5")

    inv_by_customer: dict[str, list[InvoiceInput]] = defaultdict(list)
    for item in invoice_inputs:
        inv_by_customer[item.customer_id].append(item)
    pay_by_customer: dict[str, list[PaymentInput]] = defaultdict(list)
    for item in payment_inputs:
        pay_by_customer[item.customer_id].append(item)
    prom_by_customer: dict[str, list[dict[str, object]]] = defaultdict(list)
    for item in fixture["promises_to_pay"]:
        prom_by_customer[item["customer_id"]].append(item)

    actions: Counter[str] = Counter()
    for customer_id, customer in customers.items():
        overdue = [
            row
            for row in result.invoice_results
            if row.customer_id == customer_id
            and not row.disputed
            and row.balance > Decimal("0")
            and row.days_overdue is not None
            and row.days_overdue > 0
        ]
        if not overdue:
            continue
        max_days = max(row.days_overdue for row in overdue if row.days_overdue)
        promise_inputs = [
            PromiseInput(
                status=str(p["status"]),
                promise_date=date.fromisoformat(str(p["promise_date"])),
                resolved_at=(
                    datetime.fromisoformat(str(p["resolved_at"]))
                    if p["resolved_at"]
                    else None
                ),
            )
            for p in prom_by_customer[customer_id]
        ]
        risk = calculate_risk(
            invoices=inv_by_customer[customer_id],
            payments=pay_by_customer[customer_id],
            promises=promise_inputs,
            report_date=ref_date,
        )
        has_pending = any(
            p["status"] == "pending"
            and date.fromisoformat(str(p["promise_date"])) + timedelta(days=2)
            >= ref_date
            for p in prom_by_customer[customer_id]
        )
        action = choose_suggested_action(
            tier=customer["tier"],
            risk_level=risk.level,
            max_days_overdue=max_days,
            has_pending_promise_within_grace=has_pending,
            preferred_channel=customer["preferred_channel"],
            manager_escalation_days=90,
        )
        actions[action] += 1

    # Diverse action mix: all 6 actions present, escalations are a minority.
    for expected_action in (
        "WHATSAPP",
        "CALL",
        "EMAIL",
        "WAIT",
        "TALK_TO_SALES_REP",
        "ESCALATE_TO_MANAGER",
    ):
        assert actions[expected_action] >= 3, (
            f"Expected >=3 {expected_action}: {actions}"
        )
    total_queue = sum(actions.values())
    assert actions["ESCALATE_TO_MANAGER"] / total_queue < 0.30


def test_validator_rejects_future_payment_date() -> None:
    fixture = generate_synthetic_data()
    ref_date = date.fromisoformat(fixture["metadata"]["reference_date"])
    fixture["payments"][0]["payment_date"] = (ref_date + timedelta(days=1)).isoformat()

    with pytest.raises(ValueError, match="after reference_date"):
        validate_synthetic_data(fixture)


def test_validator_rejects_promise_created_on_or_after_promise_date() -> None:
    fixture = generate_synthetic_data()
    promise = fixture["promises_to_pay"][0]
    promise["created_at"] = f"{promise['promise_date']}T00:00:00+00:00"

    with pytest.raises(ValueError, match="strictly before promise_date"):
        validate_synthetic_data(fixture)
