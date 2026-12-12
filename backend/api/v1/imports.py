from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import DataError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from auth.dependencies import AuthenticatedUser, get_tenant_access, require_permission
from auth.permissions import Permission
from db.models import AuditLog, Customer, Invoice, Payment, Tenant
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.column_mapping import merge_mapping_suggestions, propose_column_mapping
from services.data_import import (
    ALLOWED_FIELDS,
    MAX_IMPORT_BYTES,
    ImportFileError,
    ImportPreviewAlreadyConfirmedError,
    REQUIRED_FIELDS,
    clean_customer_display_name,
    consume_preview,
    decode_preview,
    encode_preview,
    normalize_customer_name_key,
    parse_upload,
    preview_payment_file,
    preview_records,
    suggest_mapping,
)
from services.llm_client import (
    LLMClient,
    LLMConfigurationError,
    LLMRequestError,
)

router = APIRouter(prefix="/imports", tags=["imports"])
logger = logging.getLogger(__name__)


class _ImportRequestError(ValueError):
    """Client-facing validation error for import request form parameters."""


def _decode_mapping(value: str, field: str) -> dict[str, str]:
    def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
        decoded: dict[str, object] = {}
        for key, item in pairs:
            if key in decoded:
                raise _ImportRequestError(
                    f"{field} cannot contain duplicate target fields."
                )
            decoded[key] = item
        return decoded

    try:
        decoded = (
            json.loads(value, object_pairs_hook=reject_duplicate_keys)
            if value.strip()
            else {}
        )
    except json.JSONDecodeError as exc:
        raise _ImportRequestError(f"{field} must be a valid JSON object.") from exc
    if not isinstance(decoded, dict) or not all(
        isinstance(key, str) and isinstance(item, str) for key, item in decoded.items()
    ):
        raise _ImportRequestError(
            f"{field} must be a JSON object of target fields to source headers."
        )
    return decoded


async def _suggest_mapping(
    *,
    headers: list[str],
    rows: list[dict[str, str]],
    deterministic: dict[str, str],
    allowed_fields: set[str],
    required_fields: set[str] | frozenset[str] = frozenset(),
) -> dict[str, str]:
    if required_fields and required_fields.issubset(deterministic):
        return deterministic
    try:
        async with LLMClient() as llm:
            model_mapping = await propose_column_mapping(
                llm,
                headers=headers,
                rows=rows,
                allowed_fields=allowed_fields,
            )
    except (
        LLMConfigurationError,
        LLMRequestError,
        json.JSONDecodeError,
        ValueError,
    ):
        logger.warning(
            "LLM column mapping failed validation or availability checks; "
            "using deterministic aliases."
        )
        return deterministic
    return merge_mapping_suggestions(
        deterministic,
        model_mapping,
        headers=headers,
        allowed_fields=allowed_fields,
    )


def _payment_target_mapping(suggested: dict[str, str]) -> dict[str, str]:
    mapping = {
        field: suggested[field]
        for field in ("invoice_number", "payment_date")
        if field in suggested
    }
    for amount_field in ("amount", "paid_amount", "invoice_amount"):
        if amount_field in suggested:
            mapping["amount"] = suggested[amount_field]
            break
    return mapping


def _payment_response_mapping(
    aliases: dict[str, str], canonical: dict[str, str]
) -> dict[str, str]:
    mapping = {
        field: canonical[field]
        for field in ("invoice_number", "payment_date")
        if field in canonical
    }
    amount = canonical.get("amount")
    if amount is not None:
        mapping["amount"] = amount
    return mapping


def _parse_skip_rows(value: str, field: str) -> set[int]:
    try:
        rows = json.loads(value)
    except json.JSONDecodeError as exc:
        raise _ImportRequestError(
            f"{field} must be a JSON array of source row numbers."
        ) from exc
    if not isinstance(rows, list) or any(
        not isinstance(number, int) or isinstance(number, bool) or number < 2
        for number in rows
    ):
        raise _ImportRequestError(
            f"{field} must contain source row numbers (2 or greater)."
        )
    return set(rows)


def _extract_row_numbers(rows: list[dict[str, str]]) -> list[int]:
    return [
        getattr(row, "source_row", position + 2) for position, row in enumerate(rows)
    ]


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
        decoded_mapping = _decode_mapping(mapping, "Mapping")
        headers, rows = parse_upload(
            file.filename or "", await file.read(MAX_IMPORT_BYTES + 1)
        )
        row_numbers = _extract_row_numbers(rows)
        proposed_mapping = suggest_mapping(headers)
        if not decoded_mapping:
            proposed_mapping = await _suggest_mapping(
                headers=headers,
                rows=rows,
                deterministic=proposed_mapping,
                allowed_fields=set(ALLOWED_FIELDS),
                required_fields=frozenset(REQUIRED_FIELDS),
            )
        decoded_mapping = decoded_mapping or proposed_mapping
        existing_numbers = {invoice.invoice_number for invoice in access.list(Invoice)}
        result = preview_records(
            headers,
            rows,
            decoded_mapping,
            report_date,
            existing_invoice_numbers=existing_numbers,
            row_numbers=row_numbers,
        )
        payment_preview = None
        proposed_payment_mapping: dict[str, str] | None = None
        external_payments: list[dict] = []
        if payments_file is not None:
            payment_headers, payment_rows = parse_upload(
                payments_file.filename or "",
                await payments_file.read(MAX_IMPORT_BYTES + 1),
            )
            payment_row_numbers = _extract_row_numbers(payment_rows)
            decoded_payment_mapping = _decode_mapping(
                payments_mapping, "Payments mapping"
            )
            if "paid_amount" in decoded_payment_mapping:
                decoded_payment_mapping["amount"] = decoded_payment_mapping.pop(
                    "paid_amount"
                )
            if "invoice_amount" in decoded_payment_mapping:
                decoded_payment_mapping["amount"] = decoded_payment_mapping.pop(
                    "invoice_amount"
                )
            payment_alias_mapping = suggest_mapping(payment_headers)
            proposed_payment_mapping = payment_alias_mapping
            if not decoded_payment_mapping:
                canonical_payment_mapping = await _suggest_mapping(
                    headers=payment_headers,
                    rows=payment_rows,
                    deterministic=_payment_target_mapping(payment_alias_mapping),
                    allowed_fields={"invoice_number", "payment_date", "amount"},
                    required_fields=frozenset(
                        {"invoice_number", "payment_date", "amount"}
                    ),
                )
                proposed_payment_mapping = _payment_response_mapping(
                    payment_alias_mapping, canonical_payment_mapping
                )
                decoded_payment_mapping = canonical_payment_mapping
            invalid_invoice_rows = {
                error["row"] for error in result["errors"] if error["row"] > 0
            }
            valid_invoice_rows = [
                row
                for row in result["mapped_rows"]
                if row["row"] not in invalid_invoice_rows
                and row.get("invoice_number", "").strip() not in existing_numbers
            ]
            payment_preview = preview_payment_file(
                payment_headers,
                payment_rows,
                decoded_payment_mapping,
                valid_invoice_rows,
                row_numbers=payment_row_numbers,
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
                headers,
                rows,
                decoded_mapping,
                report_date,
                external_payments,
                existing_invoice_numbers=existing_numbers,
                row_numbers=row_numbers,
            )
            result["payments_file"] = payment_preview
        token = encode_preview(
            {
                "tenant_id": str(current_user.tenant_id),
                "user_id": str(current_user.id),
                "mapping": decoded_mapping,
                "rows": rows,
                "row_numbers": row_numbers,
                "headers": headers,
                "report_date": report_date.isoformat(),
                "external_payments": external_payments,
                "payment_errors": payment_preview["errors"] if payment_preview else [],
            }
        )
    except (ImportFileError, _ImportRequestError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        await file.close()
        if payments_file is not None:
            await payments_file.close()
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
    except ImportPreviewAlreadyConfirmedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (ImportFileError, _ImportRequestError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.get("tenant_id") != str(current_user.tenant_id):
        raise HTTPException(status_code=404, detail="Import preview not found.")
    staged_user_id = payload.get("user_id")
    if staged_user_id is not None and staged_user_id != str(current_user.id):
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
        row_numbers=payload.get("row_numbers"),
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
    created_customers = created_invoices = created_payments = 0
    imported_invoices: dict[str, Invoice] = {}
    imported_customers: dict[str, Customer] = {}
    paid_as_of_report: dict[str, Decimal] = {}
    external_skipped = 0
    session = db
    try:
        # Serialize concurrent confirmations per tenant to prevent duplicate customer creation.
        if hasattr(session, "scalar"):
            session.scalar(
                select(Tenant)
                .where(Tenant.id == current_user.tenant_id)
                .with_for_update()
            )
        existing = {item.invoice_number for item in access.list(Invoice)}
        numbers = [row.get("invoice_number", "").strip() for row in mapped]
        duplicates = sorted(set(numbers) & existing)
        if duplicates:
            session.rollback()
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "Invoice numbers already exist for this tenant.",
                    "invoice_numbers": duplicates,
                },
            )
        existing_customers = access.list(Customer, for_update=True)
        customers_exact = {item.name.casefold(): item for item in existing_customers}
        customers_normalized: dict[str, Customer] = {}
        for item in existing_customers:
            customers_normalized.setdefault(
                normalize_customer_name_key(item.name), item
            )
        with session.begin_nested():
            for row in mapped:
                name = clean_customer_display_name(row["customer_name"])
                norm_key = normalize_customer_name_key(name)
                customer = customers_exact.get(
                    name.casefold()
                ) or customers_normalized.get(norm_key)
                if customer is None:
                    customer = access.insert(
                        Customer,
                        {
                            "name": name,
                            "phone": row.get("phone") or None,
                            "email": row.get("email") or None,
                            "payment_terms": row.get("payment_terms") or "Unspecified",
                            "tier": "regular",
                            "status": "active",
                            "sales_rep": row.get("sales_rep") or None,
                        },
                    )
                    customers_exact[name.casefold()] = customer
                    customers_normalized.setdefault(norm_key, customer)
                    created_customers += 1
                elif row.get("sales_rep"):
                    customer.sales_rep = row["sales_rep"]
                if customer is not None and row.get("payment_terms"):
                    customer.payment_terms = row["payment_terms"]
                amount = Decimal(row["invoice_amount"])
                has_inline_payment = bool(
                    row.get("paid_amount") and row.get("payment_date")
                )
                paid = (
                    Decimal(row["paid_amount"]) if has_inline_payment else Decimal("0")
                )
                inline_payment_is_current = bool(
                    has_inline_payment
                    and date.fromisoformat(row["payment_date"]) <= date_value
                )
                requested_status = row.get("status") or "open"
                invoice_status = (
                    "paid"
                    if inline_payment_is_current and paid >= amount
                    else requested_status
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
                        "status": invoice_status,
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
            for payment_row in payload.get("external_payments", []):
                if payment_row["row"] in payment_skips:
                    external_skipped += 1
                    continue
                invoice = imported_invoices.get(payment_row["invoice_number"])
                customer = imported_customers.get(payment_row["invoice_number"])
                if invoice is None or customer is None:
                    external_skipped += 1
                    continue
                payment_amount = Decimal(payment_row["amount"])
                payment_date = date.fromisoformat(payment_row["payment_date"])
                access.insert(
                    Payment,
                    {
                        "customer_id": customer.id,
                        "invoice_id": invoice.id,
                        "amount": payment_amount,
                        "payment_date": payment_date,
                        "method": "import",
                    },
                )
                invoice.paid_amount += payment_amount
                if payment_date <= date_value:
                    paid_as_of_report[invoice.invoice_number] += payment_amount
                if paid_as_of_report[invoice.invoice_number] >= invoice.amount:
                    invoice.status = "paid"
                created_payments += 1
            access.insert(
                AuditLog,
                {
                    "user_id": current_user.id,
                    "action": "data_import.confirm",
                    "entity_type": "data_import",
                    "entity_id": str(current_user.tenant_id),
                    "before": None,
                    "after": {
                        "report_date": date_value.isoformat(),
                        "customers_created": created_customers,
                        "invoices_created": created_invoices,
                        "payments_created": created_payments,
                        "rows_skipped": len(skips),
                        "payment_rows_skipped": len(payment_skips) + external_skipped,
                    },
                },
            )
        session.commit()
    except HTTPException:
        raise
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Import conflicts with existing tenant data; no records were imported.",
        ) from exc
    except DataError as exc:
        session.rollback()
        raise HTTPException(
            status_code=422,
            detail="Import contains values outside supported database limits; no records were imported.",
        ) from exc
    except SQLAlchemyError as exc:
        session.rollback()
        raise HTTPException(
            status_code=500,
            detail="Import could not be saved; no records were imported.",
        ) from exc
    except Exception:
        session.rollback()
        raise
    try:
        consume_preview(preview_token)
    except ImportFileError:
        logger.warning("Unable to mark import preview as consumed after commit.")
    return {
        "customers_created": created_customers,
        "invoices_created": created_invoices,
        "payments_created": created_payments,
        "rows_skipped": len(skips),
        "payment_rows_skipped": len(payment_skips) + external_skipped,
    }
