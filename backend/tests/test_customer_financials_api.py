from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from auth.dependencies import AuthenticatedUser, get_current_user, get_tenant_access
from auth.permissions import Role
from db.models import Customer, Invoice, Payment
from main import app


class CustomerFinancialsAccessStub:
    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id
        self.records: dict[type[object], list[object]] = {}
        self.list_calls = 0

    def get(self, model: type[object], record_id: UUID) -> object | None:
        return next(
            (
                record
                for record in self.records.get(model, [])
                if getattr(record, "id", None) == record_id
                and getattr(record, "tenant_id", None) == self.tenant_id
            ),
            None,
        )

    def list(
        self,
        model: type[object],
        *conditions: object,
        limit: int | None = None,
        order_by: object | None = None,
    ) -> list[object]:
        self.list_calls += 1
        records = [
            record
            for record in self.records.get(model, [])
            if getattr(record, "tenant_id", None) == self.tenant_id
        ]
        for condition in conditions:
            field_name = condition.left.key
            expected = condition.right.value
            records = [
                record for record in records if getattr(record, field_name) == expected
            ]
        return records[:limit] if limit is not None else records


@pytest.fixture
def customer_financials_client(monkeypatch: pytest.MonkeyPatch):
    tenant_id = uuid4()
    user_id = uuid4()
    customer_id = uuid4()
    access = CustomerFinancialsAccessStub(tenant_id)
    user = {"role": Role.OWNER}
    customer = SimpleNamespace(
        id=customer_id,
        tenant_id=tenant_id,
        assigned_collector=None,
    )
    invoice = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-1001",
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 11, 20),
        amount=Decimal("1000.00"),
        paid_amount=Decimal("9999.00"),
        status="open",
    )
    payment = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice.id,
        amount=Decimal("250.00"),
        payment_date=date(2026, 11, 25),
        method="bank_transfer",
    )
    other_tenant_id = uuid4()
    other_customer_id = uuid4()
    access.records[Customer] = [customer]
    access.records[Invoice] = [
        invoice,
        SimpleNamespace(
            id=uuid4(),
            tenant_id=other_tenant_id,
            customer_id=other_customer_id,
            invoice_number="OTHER-TENANT",
            invoice_date=date(2026, 1, 1),
            due_date=date(2026, 11, 20),
            amount=Decimal("9000.00"),
            paid_amount=Decimal("0.00"),
            status="open",
        ),
    ]
    access.records[Payment] = [
        payment,
        SimpleNamespace(
            id=uuid4(),
            tenant_id=other_tenant_id,
            customer_id=other_customer_id,
            invoice_id=access.records[Invoice][1].id,
            amount=Decimal("9000.00"),
            payment_date=date(2026, 11, 25),
            method="cash",
        ),
    ]

    def current_user() -> AuthenticatedUser:
        return AuthenticatedUser(
            id=user_id,
            tenant_id=tenant_id,
            name="Synthetic user",
            email="user@example.test",
            role=user["role"],
        )

    monkeypatch.setitem(app.dependency_overrides, get_current_user, current_user)
    monkeypatch.setitem(app.dependency_overrides, get_tenant_access, lambda: access)
    monkeypatch.setattr(
        "api.v1.customer_financials._utc_report_date",
        lambda: date(2026, 12, 2),
    )
    with TestClient(app) as client:
        yield client, access, user, customer_id, customer, invoice, payment
    app.dependency_overrides.clear()


def test_customer_financial_endpoints_return_tenant_scoped_values(
    customer_financials_client,
) -> None:
    client, _access, _user, customer_id, _customer, invoice, payment_record = (
        customer_financials_client
    )

    invoices = client.get(f"/api/v1/customers/{customer_id}/invoices")
    payments = client.get(f"/api/v1/customers/{customer_id}/payments")

    assert invoices.status_code == 200, invoices.text
    invoice_body = invoices.json()
    assert invoice_body["report_date"] == "2026-12-02"
    assert invoice_body["total_outstanding"] == "750.00"
    assert invoice_body["overdue_amount"] == "750.00"
    assert invoice_body["disputed_outstanding"] == "0"
    assert invoice_body["disputed_invoice_count"] == 0
    assert invoice_body["total_credit_balance"] == "0"
    assert invoice_body["invoices"] == [
        {
            "id": str(invoice.id),
            "invoice_number": "INV-1001",
            "amount": "1000.00",
            "paid_amount": "250.00",
            "balance": "750.00",
            "credit_balance": "0",
            "due_date": "2026-11-20",
            "status": "open",
            "days_overdue": 12,
            "dispute_reason": None,
        }
    ]
    assert payments.status_code == 200, payments.text
    assert payments.json() == [
        {
            "id": str(payment_record.id),
            "invoice_id": str(invoice.id),
            "invoice_number": "INV-1001",
            "amount": "250.00",
            "payment_date": "2026-11-25",
            "method": "bank_transfer",
        }
    ]
    assert "OTHER-TENANT" not in invoices.text
    assert "9000.00" not in payments.text


def test_collector_cannot_read_financials_for_unassigned_customer(
    customer_financials_client,
) -> None:
    client, access, user, customer_id, customer, _invoice, _payment = (
        customer_financials_client
    )
    user["role"] = Role.COLLECTOR
    customer.assigned_collector = uuid4()

    invoices = client.get(f"/api/v1/customers/{customer_id}/invoices")
    payments = client.get(f"/api/v1/customers/{customer_id}/payments")

    assert invoices.status_code == 403
    assert payments.status_code == 403
    assert access.list_calls == 0


def test_customer_financial_endpoints_reject_broken_payment_links(
    customer_financials_client,
) -> None:
    client, access, _user, customer_id, _customer, _invoice, _payment = (
        customer_financials_client
    )
    access.records[Payment].append(
        SimpleNamespace(
            id=uuid4(),
            tenant_id=access.tenant_id,
            customer_id=customer_id,
            invoice_id=uuid4(),
            amount=Decimal("10.00"),
            payment_date=date(2026, 11, 25),
            method="cash",
        )
    )

    invoices = client.get(f"/api/v1/customers/{customer_id}/invoices")
    payments = client.get(f"/api/v1/customers/{customer_id}/payments")

    assert invoices.status_code == 500
    assert payments.status_code == 500
    assert "invalid payment link" in invoices.json()["detail"]
