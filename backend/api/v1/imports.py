from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth.dependencies import AuthenticatedUser, get_tenant_access, require_permission
from auth.permissions import Permission
from db.models import Customer, Invoice, Payment
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.data_import import (
    MAX_IMPORT_BYTES,
    ImportFileError,
    decode_preview,
    encode_preview,
    parse_upload,
    preview_payment_file,
    preview_records,
    suggest_mapping,
)

router = APIRouter(prefix="/imports", tags=["imports"])


def _parse_skip_rows(value: str, field: str) -> set[int]:
    try:
        rows = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{field} must be a JSON array of source row numbers."
        ) from exc
    if not isinstance(rows, list) or any(
        not isinstance(number, int) or isinstance(number, bool) or number < 2
        for number in rows
    ):
        raise ValueError(f"{field} must contain source row numbers (2 or greater).")
    return set(rows)


@router.post("/preview")
async def create_import_preview(
    file: Annotated[UploadFile, File()],
    report_date: Annotated[date, Form()],
    current_user: Annotated[
        AuthenticatedUser,
        Depends(require_permission(Permission.IMPORT_DATA_AND_POLICIES)),
    ],
    mapping: Annotated[str, Form()] = "",
    payments_file: Annotated[UploadFile | None, File()] = None,
    payments_mapping: Annotated[str, Form()] = "",
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> dict:
    try:
        decoded_mapping = json.loads(mapping) if mapping.strip() else {}
        if not isinstance(decoded_mapping, dict) or not all(
            isinstance(k, str) and isinstance(v, str)
            for k, v in decoded_mapping.items()
        ):
            raise ValueError(
                "Mapping must be a JSON object of target fields to source headers."
            )
        headers, rows = parse_upload(
            file.filename or "", await file.read(MAX_IMPORT_BYTES + 1)
        )
        proposed_mapping = suggest_mapping(headers)
        decoded_mapping = decoded_mapping or proposed_mapping
        result = preview_records(headers, rows, decoded_mapping, report_date)
        existing_numbers = {invoice.invoice_number for invoice in access.list(Invoice)}
        payment_preview = None
        external_payments: list[dict] = []
        if payments_file is not None:
            payment_headers, payment_rows = parse_upload(
                payments_file.filename or "",
                await payments_file.read(MAX_IMPORT_BYTES + 1),
            )
            decoded_payment_mapping = (
                json.loads(payments_mapping) if payments_mapping.strip() else {}
            )
            if not isinstance(decoded_payment_mapping, dict) or not all(
                isinstance(k, str) and isinstance(v, str)
                for k, v in decoded_payment_mapping.items()
            ):
                raise ValueError("Payments mapping must be a JSON object.")
            proposed_payment_mapping = suggest_mapping(payment_headers)
            decoded_payment_mapping = decoded_payment_mapping or {
                **{
                    field: proposed_payment_mapping[field]
                    for field in ("invoice_number", "payment_date")
                    if field in proposed_payment_mapping
                },
                **(
                    {"amount": proposed_payment_mapping["paid_amount"]}
                    if "paid_amount" in proposed_payment_mapping
                    else (
                        {"amount": proposed_payment_mapping["invoice_amount"]}
                        if "invoice_amount" in proposed_payment_mapping
                        else {}
                    )
                ),
            }
            valid_invoice_rows = [
                row
                for row in result["mapped_rows"]
                if row["row"]
                not in {error["row"] for error in result["errors"] if error["row"] > 0}
                and row.get("invoice_number", "").strip() not in existing_numbers
            ]
            payment_preview = preview_payment_file(
                payment_headers,
                payment_rows,
                decoded_payment_mapping,
                valid_invoice_rows,
            )
            payment_preview["source_headers"] = payment_headers
            invalid_payment_rows = {
                error["row"] for error in payment_preview["errors"] if error["row"] > 0
            }
            external_payments = [
                row.copy()
                for row in payment_preview["mapped_payments"]
                if row["row"] not in invalid_payment_rows
            ]
            result = preview_records(
                headers, rows, decoded_mapping, report_date, external_payments
            )
            result["payments_file"] = payment_preview
        for row in result["mapped_rows"]:
            number = row.get("invoice_number", "").strip()
            if number and number in existing_numbers:
                result["errors"].append(
                    {
                        "row": row["row"],
                        "field": "invoice_number",
                        "reason": f"Invoice {number} already exists for this tenant.",
                    }
                )
                result["error_rows"] = len(
                    {error["row"] for error in result["errors"] if error["row"] > 0}
                )
        result["valid_rows"] = max(
            0,
            len(result["mapped_rows"])
            - len({error["row"] for error in result["errors"] if error["row"] > 0}),
        )
        token = encode_preview(
            {
                "tenant_id": str(current_user.tenant_id),
                "mapping": decoded_mapping,
                "rows": rows,
                "headers": headers,
                "report_date": report_date.isoformat(),
                "external_payments": external_payments,
                "payment_errors": payment_preview["errors"] if payment_preview else [],
            }
        )
    except (ImportFileError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        **result,
        "source_headers": headers,
        "suggested_mapping": proposed_mapping,
        "suggested_payments_mapping": (
            proposed_payment_mapping if payments_file is not None else None
        ),
        "payments_file": payment_preview,
        "preview_token": token,
        "expires_in_seconds": 1800,
    }


@router.post("/confirm")
def confirm_import(
    preview_token: Annotated[str, Form()],
    skip_rows: Annotated[str, Form()] = "[]",
    skip_payment_rows: Annotated[str, Form()] = "[]",
    current_user: AuthenticatedUser = Depends(
        require_permission(Permission.IMPORT_DATA_AND_POLICIES)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> dict:
    try:
        payload = decode_preview(preview_token)
        skips = _parse_skip_rows(skip_rows, "skip_rows")
        payment_skips = _parse_skip_rows(skip_payment_rows, "skip_payment_rows")
    except (ImportFileError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.get("tenant_id") != str(current_user.tenant_id):
        raise HTTPException(status_code=404, detail="Import preview not found.")
    mapping = payload["mapping"]
    date_value = date.fromisoformat(payload["report_date"])
    preview = preview_records(
        payload["headers"],
        payload["rows"],
        mapping,
        date_value,
        [
            {key: value for key, value in row.items() if key != "row"}
            for row in payload.get("external_payments", [])
        ],
    )
    global_errors = [error for error in preview["errors"] if error["row"] == 0]
    if global_errors:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Correct the column mapping before confirming.",
                "errors": global_errors,
            },
        )
    bad_rows = {error["row"] for error in preview["errors"] if error["row"] > 0}
    # Skip malformed rows only when the caller explicitly selected them.
    unskipped_errors = bad_rows - skips
    if unskipped_errors:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Fix or skip every invalid row before confirming.",
                "rows": sorted(unskipped_errors),
            },
        )
    payment_errors = payload.get("payment_errors", [])
    global_payment_errors = [error for error in payment_errors if error["row"] == 0]
    if global_payment_errors:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Correct the payments column mapping before confirming.",
                "errors": global_payment_errors,
            },
        )
    bad_payment_rows = {error["row"] for error in payment_errors if error["row"] > 0}
    if bad_payment_rows - payment_skips:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Fix or skip every invalid payment row before confirming.",
                "rows": sorted(bad_payment_rows - payment_skips),
            },
        )
    mapped = [
        row
        for row in preview["mapped_rows"]
        if row["row"] not in skips and row["row"] not in bad_rows
    ]
    existing = {item.invoice_number for item in access.list(Invoice)}
    numbers = [row.get("invoice_number", "").strip() for row in mapped]
    duplicates = sorted(set(numbers) & existing)
    if duplicates:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Invoice numbers already exist for this tenant.",
                "invoice_numbers": duplicates,
            },
        )
    customers = {item.name.casefold(): item for item in access.list(Customer)}
    created_customers = created_invoices = created_payments = 0
    imported_invoices: dict[str, Invoice] = {}
    imported_customers: dict[str, Customer] = {}
    paid_as_of_report: dict[str, Decimal] = {}
    session = db
    try:
        with session.begin_nested():
            for row in mapped:
                name = row["customer_name"].strip()
                customer = customers.get(name.casefold())
                if customer is None:
                    customer = access.insert(
                        Customer,
                        {
                            "name": name,
                            "payment_terms": row.get("payment_terms") or "Unspecified",
                            "tier": "regular",
                            "status": "active",
                            "sales_rep": row.get("sales_rep") or None,
                        },
                    )
                    customers[name.casefold()] = customer
                    created_customers += 1
                elif row.get("sales_rep"):
                    customer.sales_rep = row["sales_rep"]
                if customer is not None and row.get("payment_terms"):
                    customer.payment_terms = row["payment_terms"]
                amount = Decimal(row["invoice_amount"])
                paid = (
                    Decimal(row["paid_amount"])
                    if row.get("paid_amount")
                    else Decimal("0")
                )
                inline_payment_is_current = bool(
                    row.get("payment_date")
                    and date.fromisoformat(row["payment_date"])
                    <= date.fromisoformat(payload["report_date"])
                )
                invoice = access.insert(
                    Invoice,
                    {
                        "customer_id": customer.id,
                        "invoice_number": row["invoice_number"].strip(),
                        "invoice_date": date.fromisoformat(row["invoice_date"]),
                        "due_date": date.fromisoformat(row["due_date"]),
                        "amount": amount,
                        "paid_amount": paid,
                        "status": (
                            "paid"
                            if inline_payment_is_current and paid >= amount
                            else "open"
                        ),
                    },
                )
                created_invoices += 1
                imported_invoices[invoice.invoice_number] = invoice
                imported_customers[invoice.invoice_number] = customer
                paid_as_of_report[invoice.invoice_number] = (
                    paid if inline_payment_is_current else Decimal("0")
                )
                if row.get("paid_amount") and row.get("payment_date"):
                    access.insert(
                        Payment,
                        {
                            "customer_id": customer.id,
                            "invoice_id": invoice.id,
                            "amount": paid,
                            "payment_date": date.fromisoformat(row["payment_date"]),
                            "method": "import",
                        },
                    )
                    created_payments += 1
            external_skipped = 0
            for payment_row in payload.get("external_payments", []):
                if payment_row["row"] in payment_skips:
                    external_skipped += 1
                    continue
                invoice = imported_invoices.get(payment_row["invoice_number"])
                customer = imported_customers.get(payment_row["invoice_number"])
                if invoice is None or customer is None:
                    external_skipped += 1
                    continue
                access.insert(
                    Payment,
                    {
                        "customer_id": customer.id,
                        "invoice_id": invoice.id,
                        "amount": Decimal(payment_row["amount"]),
                        "payment_date": date.fromisoformat(payment_row["payment_date"]),
                        "method": "import",
                    },
                )
                invoice.paid_amount += Decimal(payment_row["amount"])
                if date.fromisoformat(payment_row["payment_date"]) <= date_value:
                    paid_as_of_report[invoice.invoice_number] += Decimal(
                        payment_row["amount"]
                    )
                if paid_as_of_report[invoice.invoice_number] >= invoice.amount:
                    invoice.status = "paid"
                created_payments += 1
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Import conflicts with existing tenant data; no records were imported.",
        ) from exc
    except Exception:
        session.rollback()
        raise
    return {
        "customers_created": created_customers,
        "invoices_created": created_invoices,
        "payments_created": created_payments,
        "rows_skipped": len(skips),
        "payment_rows_skipped": len(payment_skips) + external_skipped,
    }
