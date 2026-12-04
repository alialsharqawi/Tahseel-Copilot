from __future__ import annotations

import asyncio
import json
import os
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException, UploadFile
from openpyxl import Workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from api.v1.imports import confirm_import, create_import_preview
from auth.dependencies import AuthenticatedUser
from auth.permissions import Role
from db.models import Customer, Invoice, Payment, Tenant, User
from db.tenant_access import TenantContext, TenantScopedDataAccess
from services.data_import import encode_preview

BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_preview_does_not_count_unmapped_only_rows_as_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    user = AuthenticatedUser(
        uuid4(), uuid4(), "Synthetic Owner", "owner@example.test", Role.OWNER
    )

    class EmptyAccess:
        def list(self, model):
            return []

    result = asyncio.run(
        create_import_preview(
            upload(
                "invoices.csv",
                "Client,No,Issued,Due,Amount,Note\n,,,,,Unmapped data\n",
            ),
            date(2026, 12, 1),
            user,
            json.dumps(
                {
                    "customer_name": "Client",
                    "invoice_number": "No",
                    "invoice_date": "Issued",
                    "due_date": "Due",
                    "invoice_amount": "Amount",
                }
            ),
            None,
            "",
            EmptyAccess(),
        )
    )

    assert result["row_count"] == 1
    assert result["valid_rows"] == 0


def test_confirm_rejects_non_array_skip_rows_with_bad_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    user = AuthenticatedUser(
        uuid4(), uuid4(), "Synthetic Owner", "owner@example.test", Role.OWNER
    )
    token = encode_preview({"tenant_id": str(user.tenant_id)})

    with pytest.raises(HTTPException) as error:
        confirm_import(token, "1", "[]", user, None, None)

    assert error.value.status_code == 400


@pytest.fixture
def postgres_session(monkeypatch: pytest.MonkeyPatch):
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run import PostgreSQL integration tests.")
    monkeypatch.setenv("DATABASE_URL", database_url)
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    command.upgrade(Config(str(BACKEND_DIR / "alembic.ini")), "head")
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            session = Session(bind=connection, join_transaction_mode="create_savepoint")
            try:
                yield session
            finally:
                session.close()
                transaction.rollback()
    finally:
        engine.dispose()


def test_llm_mapping_is_used_only_as_a_preview_suggestion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    user = AuthenticatedUser(
        uuid4(), uuid4(), "Synthetic Owner", "owner@example.test", Role.OWNER
    )

    headers = [
        "Customer: Fatma Example",
        "Invoice Ref ID-778812",
        "Issued Date: 2026-11-01",
        "Due Date buyer@example.test",
        "Invoice Amount Acme Holdings",
    ]

    class FakeLLM:
        request = None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def complete(self, **kwargs):
            self.request = kwargs
            return type(
                "Response",
                (),
                {
                    "content": (
                        '{"mapping":{"customer_name":"column_1",'
                        '"invoice_number":"column_2",'
                        '"invoice_date":"column_3",'
                        '"due_date":"column_4",'
                        '"invoice_amount":"column_5"}}'
                    )
                },
            )()

    fake_llm = FakeLLM()
    monkeypatch.setattr("api.v1.imports.LLMClient", lambda: fake_llm)

    class EmptyAccess:
        inserts = 0

        def list(self, model):
            return []

        def insert(self, *_args, **_kwargs):
            self.inserts += 1
            raise AssertionError("Preview must not write import records.")

    access = EmptyAccess()
    csv_content = (
        ",".join(headers)
        + "\n"
        + "Synthetic Customer,INV-SYNTHETIC,2026-11-01,2026-12-01,1000\n"
    )
    result = asyncio.run(
        create_import_preview(
            upload("receivables.csv", csv_content),
            date(2026, 12, 1),
            user,
            "",
            None,
            "",
            access,
        )
    )

    assert result["suggested_mapping"] == {
        "customer_name": headers[0],
        "invoice_number": headers[1],
        "invoice_date": headers[2],
        "due_date": headers[3],
        "invoice_amount": headers[4],
    }
    assert result["valid_rows"] == 1
    assert result["preview_token"]
    assert access.inserts == 0
    assert fake_llm.request is not None
    provider_payload = json.dumps(fake_llm.request, ensure_ascii=True)
    for private_value in (
        *headers,
        "Fatma Example",
        "ID-778812",
        "buyer@example.test",
        "Acme Holdings",
        "Synthetic Customer",
        "INV-SYNTHETIC",
        "1000",
    ):
        assert private_value not in provider_payload
    assert "column_1" in provider_payload


def seed_owner(
    session: Session, label: str
) -> tuple[AuthenticatedUser, TenantScopedDataAccess]:
    suffix = uuid4().hex
    tenant = Tenant(name=f"T030 {label} {suffix}", industry="distribution")
    session.add(tenant)
    session.flush()
    user = User(
        tenant_id=tenant.id,
        name=f"Synthetic {label}",
        email=f"t030-{suffix}@example.test",
        password_hash="synthetic-test-hash",
        role=Role.OWNER.value,
    )
    session.add(user)
    session.flush()
    return (
        AuthenticatedUser(user.id, tenant.id, user.name, user.email, Role.OWNER),
        TenantScopedDataAccess(session, TenantContext(tenant.id)),
    )


def upload(filename: str, content: str) -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(content.encode("utf-8")))


def upload_bytes(filename: str, content: bytes) -> UploadFile:
    return UploadFile(filename=filename, file=BytesIO(content))


def test_csv_preview_returns_original_headers_and_preserves_response_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    user = AuthenticatedUser(
        uuid4(), uuid4(), "Synthetic Owner", "owner@example.test", Role.OWNER
    )

    class EmptyAccess:
        def list(self, model):
            return []

    result = asyncio.run(
        create_import_preview(
            upload(
                "receivables.csv",
                "Client,Invoice Number,Invoice Date,Due Date,Invoice Amount,Remarks\n"
                "Synthetic Co,INV-HEADERS,2026-11-01,2026-12-01,1000,Review later\n",
            ),
            date(2026, 12, 1),
            user,
            "",
            None,
            "",
            EmptyAccess(),
        )
    )

    assert result["source_headers"] == [
        "Client",
        "Invoice Number",
        "Invoice Date",
        "Due Date",
        "Invoice Amount",
        "Remarks",
    ]
    assert set(result) == {
        "row_count",
        "valid_rows",
        "error_rows",
        "errors",
        "warnings",
        "mapped_rows",
        "summary",
        "suggested_mapping",
        "suggested_payments_mapping",
        "payments_file",
        "preview_token",
        "expires_in_seconds",
        "source_headers",
    }
    assert result["row_count"] == 1
    assert result["valid_rows"] == 1
    assert result["error_rows"] == 0
    assert result["errors"] == []
    assert result["warnings"] == [
        {"field": "columns", "reason": "Unmapped source column: Remarks"}
    ]
    assert result["mapped_rows"] == [
        {
            "row": 2,
            "customer_name": "Synthetic Co",
            "invoice_number": "INV-HEADERS",
            "invoice_date": "2026-11-01",
            "due_date": "2026-12-01",
            "invoice_amount": "1000",
        }
    ]
    assert result["summary"] == {
        "customers": 1,
        "invoices": 1,
        "payments": 0,
        "outstanding_balance": "1000",
    }
    assert result["suggested_mapping"] == {
        "customer_name": "Client",
        "invoice_number": "Invoice Number",
        "invoice_date": "Invoice Date",
        "due_date": "Due Date",
        "invoice_amount": "Invoice Amount",
    }
    assert result["suggested_payments_mapping"] is None
    assert result["payments_file"] is None
    assert isinstance(result["preview_token"], str)
    assert result["preview_token"]
    assert result["expires_in_seconds"] == 1800


def test_preview_returns_payment_source_headers_for_mapping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    user = AuthenticatedUser(
        uuid4(), uuid4(), "Synthetic Owner", "owner@example.test", Role.OWNER
    )

    class EmptyAccess:
        def list(self, model):
            return []

    result = asyncio.run(
        create_import_preview(
            upload(
                "receivables.csv",
                "Client,Invoice Number,Invoice Date,Due Date,Invoice Amount\n"
                "Synthetic Co,INV-PAYMENT,2026-11-01,2026-12-01,1000\n",
            ),
            date(2026, 12, 1),
            user,
            json.dumps(
                {
                    "customer_name": "Client",
                    "invoice_number": "Invoice Number",
                    "invoice_date": "Invoice Date",
                    "due_date": "Due Date",
                    "invoice_amount": "Invoice Amount",
                }
            ),
            upload(
                "payments.csv",
                "Invoice Ref,Paid On,Amount,Remarks\n"
                "INV-PAYMENT,2026-11-15,200,Partial payment\n",
            ),
            json.dumps(
                {
                    "invoice_number": "Invoice Ref",
                    "payment_date": "Paid On",
                    "amount": "Amount",
                }
            ),
            EmptyAccess(),
        )
    )

    assert result["payments_file"] == {
        "row_count": 1,
        "mapped_payments": [
            {
                "invoice_number": "INV-PAYMENT",
                "payment_date": "2026-11-15",
                "amount": "200",
                "row": 2,
                "customer_name": "Synthetic Co",
            }
        ],
        "errors": [],
        "warnings": [
            {"field": "columns", "reason": "Unmapped payment column: Remarks"}
        ],
        "source_headers": ["Invoice Ref", "Paid On", "Amount", "Remarks"],
    }


def test_returned_paid_amount_payment_mapping_round_trips(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    user = AuthenticatedUser(
        uuid4(), uuid4(), "Synthetic Owner", "owner@example.test", Role.OWNER
    )

    class EmptyAccess:
        def list(self, model):
            return []

    access = EmptyAccess()
    result = asyncio.run(
        create_import_preview(
            upload(
                "receivables.csv",
                "Client,Invoice Number,Invoice Date,Due Date,Invoice Amount\n"
                "Synthetic Co,INV-ROUNDTRIP,2026-11-01,2026-12-01,1000\n",
            ),
            date(2026, 12, 1),
            user,
            json.dumps(
                {
                    "customer_name": "Client",
                    "invoice_number": "Invoice Number",
                    "invoice_date": "Invoice Date",
                    "due_date": "Due Date",
                    "invoice_amount": "Invoice Amount",
                }
            ),
            upload(
                "payments.csv",
                "Invoice Ref,Paid On,Paid Amount\nINV-ROUNDTRIP,2026-11-15,200\n",
            ),
            "",
            access,
        )
    )

    suggested = result["suggested_payments_mapping"]
    assert suggested is not None
    assert suggested["amount"] == "Paid Amount"

    second_preview = asyncio.run(
        create_import_preview(
            upload(
                "receivables.csv",
                "Client,Invoice Number,Invoice Date,Due Date,Invoice Amount\n"
                "Synthetic Co,INV-ROUNDTRIP,2026-11-01,2026-12-01,1000\n",
            ),
            date(2026, 12, 1),
            user,
            json.dumps(
                {
                    "customer_name": "Client",
                    "invoice_number": "Invoice Number",
                    "invoice_date": "Invoice Date",
                    "due_date": "Due Date",
                    "invoice_amount": "Invoice Amount",
                }
            ),
            upload(
                "payments.csv",
                "Invoice Ref,Paid On,Paid Amount\nINV-ROUNDTRIP,2026-11-15,200\n",
            ),
            json.dumps(suggested),
            access,
        )
    )

    assert not any(
        error["row"] == 0 for error in second_preview["payments_file"]["errors"]
    )


def test_xlsx_preview_returns_original_headers_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    user = AuthenticatedUser(
        uuid4(), uuid4(), "Synthetic Owner", "owner@example.test", Role.OWNER
    )
    workbook = Workbook()
    sheet = workbook.active
    headers = [
        "Client",
        "Invoice Number",
        "Invoice Date",
        "Due Date",
        "Invoice Amount",
        "Remarks",
    ]
    sheet.append(headers)
    sheet.append(
        [
            "Synthetic Co",
            "INV-XLSX-HEADERS",
            "2026-11-01",
            "2026-12-01",
            "1000",
            "Review later",
        ]
    )
    stream = BytesIO()
    workbook.save(stream)

    class EmptyAccess:
        def list(self, model):
            return []

    result = asyncio.run(
        create_import_preview(
            upload_bytes("receivables.xlsx", stream.getvalue()),
            date(2026, 12, 1),
            user,
            "",
            None,
            "",
            EmptyAccess(),
        )
    )

    assert result["source_headers"] == headers
    assert result["source_headers"][-1] == "Remarks"
    assert result["suggested_mapping"]["invoice_amount"] == "Invoice Amount"
    assert result["mapped_rows"][0]["invoice_number"] == "INV-XLSX-HEADERS"


def test_postgres_preview_is_read_only_confirm_persists_and_replay_is_blocked(
    postgres_session: Session,
) -> None:
    user, access = seed_owner(postgres_session, "persist")
    result = asyncio.run(
        create_import_preview(
            upload(
                "invoices.csv",
                "Client,Invoice Number,Invoice Date,Due Date,Invoice Amount\n"
                "Synthetic Co,INV-T030-1,2026-11-01,2026-12-15,10000\n",
            ),
            date(2026, 12, 1),
            user,
            json.dumps(
                {
                    "customer_name": "Client",
                    "invoice_number": "Invoice Number",
                    "invoice_date": "Invoice Date",
                    "due_date": "Due Date",
                    "invoice_amount": "Invoice Amount",
                }
            ),
            upload(
                "payments.csv",
                "Invoice Number,Payment Date,Amount\n"
                "INV-T030-1,2026-11-15,2500\n"
                "INV-T030-1,2026-11-28,1500\n",
            ),
            json.dumps(
                {
                    "invoice_number": "Invoice Number",
                    "payment_date": "Payment Date",
                    "amount": "Amount",
                }
            ),
            access,
        )
    )
    assert result["summary"]["outstanding_balance"] == "6000"
    assert access.list(Invoice) == []
    assert access.list(Payment) == []

    persisted = confirm_import(
        result["preview_token"], "[]", "[]", user, access, postgres_session
    )
    assert persisted["invoices_created"] == 1
    assert persisted["payments_created"] == 2
    invoice = postgres_session.scalar(
        select(Invoice).where(Invoice.invoice_number == "INV-T030-1")
    )
    assert invoice is not None
    assert invoice.paid_amount == Decimal("4000")
    payments = access.list(Payment, Payment.invoice_id == invoice.id)
    assert sum((item.amount for item in payments), Decimal("0")) == Decimal("4000")
    with pytest.raises(HTTPException) as error:
        confirm_import(
            result["preview_token"], "[]", "[]", user, access, postgres_session
        )
    assert error.value.status_code == 409
    assert len(access.list(Payment, Payment.invoice_id == invoice.id)) == 2


def test_postgres_confirm_skips_invalid_payment_rows_only_when_selected(
    postgres_session: Session,
) -> None:
    user, access = seed_owner(postgres_session, "payment-skips")
    result = asyncio.run(
        create_import_preview(
            upload(
                "invoices.csv",
                "Client,Invoice Number,Invoice Date,Due Date,Invoice Amount\n"
                "Synthetic Co,INV-T030-SKIP,2026-11-01,2026-12-15,10000\n",
            ),
            date(2026, 12, 1),
            user,
            json.dumps(
                {
                    "customer_name": "Client",
                    "invoice_number": "Invoice Number",
                    "invoice_date": "Invoice Date",
                    "due_date": "Due Date",
                    "invoice_amount": "Invoice Amount",
                }
            ),
            upload(
                "payments.csv",
                "Invoice Number,Payment Date,Amount\n"
                "INV-T030-SKIP,2026-11-15,2500\n"
                "INV-T030-SKIP,2026-11-28,0\n",
            ),
            json.dumps(
                {
                    "invoice_number": "Invoice Number",
                    "payment_date": "Payment Date",
                    "amount": "Amount",
                }
            ),
            access,
        )
    )
    assert result["payments_file"]["errors"] == [
        {
            "row": 3,
            "field": "payment",
            "reason": "Payment amount must be positive with at most two fractional digits.",
        }
    ]

    with pytest.raises(HTTPException) as error:
        confirm_import(
            result["preview_token"], "[]", "[]", user, access, postgres_session
        )
    assert error.value.status_code == 422
    assert error.value.detail == {
        "message": "Fix or skip every invalid payment row before confirming.",
        "rows": [3],
    }
    assert access.list(Customer) == []
    assert access.list(Invoice) == []
    assert access.list(Payment) == []

    confirmed = confirm_import(
        result["preview_token"], "[]", "[3]", user, access, postgres_session
    )
    assert confirmed == {
        "customers_created": 1,
        "invoices_created": 1,
        "payments_created": 1,
        "rows_skipped": 0,
        "payment_rows_skipped": 1,
    }
    invoice = postgres_session.scalar(
        select(Invoice).where(Invoice.invoice_number == "INV-T030-SKIP")
    )
    assert invoice is not None
    assert invoice.paid_amount == Decimal("2500")
    payments = access.list(Payment, Payment.invoice_id == invoice.id)
    assert [(payment.amount, payment.payment_date) for payment in payments] == [
        (Decimal("2500"), date(2026, 11, 15))
    ]


def test_postgres_preview_reports_existing_invoice_without_writing(
    postgres_session: Session,
) -> None:
    user, access = seed_owner(postgres_session, "duplicate")
    customer = access.insert(
        Customer,
        {
            "name": "Old customer",
            "payment_terms": "Net 30",
            "tier": "regular",
            "status": "active",
        },
    )
    access.insert(
        Invoice,
        {
            "customer_id": customer.id,
            "invoice_number": "INV-DUP",
            "invoice_date": date(2026, 11, 1),
            "due_date": date(2026, 12, 1),
            "amount": Decimal("10.00"),
            "paid_amount": Decimal("0.00"),
            "status": "open",
        },
    )
    before = len(access.list(Invoice))
    result = asyncio.run(
        create_import_preview(
            upload(
                "invoices.csv",
                "Client,No,Issued,Due,Amount\nAcme,INV-DUP,2026-11-01,2026-12-01,15\n",
            ),
            date(2026, 12, 1),
            user,
            json.dumps(
                {
                    "customer_name": "Client",
                    "invoice_number": "No",
                    "invoice_date": "Issued",
                    "due_date": "Due",
                    "invoice_amount": "Amount",
                }
            ),
            None,
            "",
            access,
        )
    )
    assert any(error["field"] == "invoice_number" for error in result["errors"])
    assert len(access.list(Invoice)) == before


def test_postgres_preview_token_is_tenant_bound(
    postgres_session: Session,
) -> None:
    user_a, access_a = seed_owner(postgres_session, "tenant-a")
    user_b, access_b = seed_owner(postgres_session, "tenant-b")
    customer_b = access_b.insert(
        Customer,
        {
            "name": "Tenant B Customer",
            "payment_terms": "Net 30",
            "tier": "regular",
            "status": "active",
        },
    )
    access_b.insert(
        Invoice,
        {
            "customer_id": customer_b.id,
            "invoice_number": "INV-ISO",
            "invoice_date": date(2026, 11, 1),
            "due_date": date(2026, 12, 1),
            "amount": Decimal("15"),
            "paid_amount": Decimal("0"),
            "status": "open",
        },
    )
    result = asyncio.run(
        create_import_preview(
            upload(
                "invoices.csv",
                "Client,No,Issued,Due,Amount\nAcme,INV-ISO,2026-11-01,2026-12-01,15\n",
            ),
            date(2026, 12, 1),
            user_a,
            json.dumps(
                {
                    "customer_name": "Client",
                    "invoice_number": "No",
                    "invoice_date": "Issued",
                    "due_date": "Due",
                    "invoice_amount": "Amount",
                }
            ),
            None,
            "",
            access_a,
        )
    )
    assert not any(error["field"] == "invoice_number" for error in result["errors"])
    with pytest.raises(HTTPException) as error:
        confirm_import(
            result["preview_token"], "[]", "[]", user_b, access_b, postgres_session
        )
    assert error.value.status_code == 404
    assert [item.invoice_number for item in access_b.list(Invoice)] == ["INV-ISO"]


def test_postgres_failed_confirmation_rolls_back_customer_insert(
    postgres_session: Session,
) -> None:
    user, access = seed_owner(postgres_session, "rollback")
    result = asyncio.run(
        create_import_preview(
            upload(
                "invoices.csv",
                "Client,No,Issued,Due,Amount\nNew Co,INV-ROLLBACK,2026-11-01,2026-12-01,15\n",
            ),
            date(2026, 12, 1),
            user,
            json.dumps(
                {
                    "customer_name": "Client",
                    "invoice_number": "No",
                    "invoice_date": "Issued",
                    "due_date": "Due",
                    "invoice_amount": "Amount",
                }
            ),
            None,
            "",
            access,
        )
    )

    class FailingAccess(TenantScopedDataAccess):
        def insert(self, model, values):
            if model is Invoice:
                raise RuntimeError("synthetic persistence failure")
            return super().insert(model, values)

    failing_access = FailingAccess(postgres_session, TenantContext(user.tenant_id))
    with pytest.raises(RuntimeError, match="synthetic persistence failure"):
        confirm_import(
            result["preview_token"], "[]", "[]", user, failing_access, postgres_session
        )
    assert failing_access.list(Customer) == []
    assert failing_access.list(Invoice) == []
