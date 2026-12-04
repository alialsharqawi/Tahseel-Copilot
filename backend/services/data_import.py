from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from core.receivables import (
    InvoiceInput,
    PaymentInput,
    ReceivablesValidationError,
    calculate_receivables,
)

MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_ROWS = 10_000
MAX_IMPORT_COLUMNS = 100
REQUIRED_FIELDS = (
    "customer_name",
    "invoice_number",
    "invoice_date",
    "due_date",
    "invoice_amount",
)
ALLOWED_FIELDS = frozenset(
    (*REQUIRED_FIELDS, "paid_amount", "payment_date", "sales_rep", "payment_terms")
)
HEADER_ALIASES = {
    "customer_name": {
        "customer",
        "customername",
        "client",
        "clientname",
        "debtor",
        "company",
        "companyname",
    },
    "invoice_number": {
        "invoicenumber",
        "invoiceno",
        "invoiceref",
        "invoicereference",
        "reference",
        "ref",
        "documentnumber",
    },
    "invoice_date": {"invoicedate", "issuedate", "issued", "dateissued"},
    "due_date": {"duedate", "paymentduedate", "settlementdue"},
    "invoice_amount": {"invoiceamount", "amount", "total", "invoicetotal", "nettotal"},
    "paid_amount": {"paidamount", "amountpaid", "paymentamount"},
    "payment_date": {"paymentdate", "datepaid", "paidon"},
    "sales_rep": {"salesrep", "salesperson", "accountmanager"},
    "payment_terms": {"paymentterms", "terms", "creditterms"},
}


class ImportFileError(ValueError):
    pass


def _ensure_unique_headers(headers: list[str]) -> None:
    seen: set[str] = set()
    for header in headers:
        if header in seen:
            raise ImportFileError(
                "Duplicate source headers are not supported. "
                "Rename repeated column names and upload the file again."
            )
        seen.add(header)


def suggest_mapping(headers: list[str]) -> dict[str, str]:
    """Suggest common header aliases without sending file contents to a model."""
    normalized = {
        "".join(
            character for character in header.casefold() if character.isalnum()
        ): header
        for header in headers
    }
    return {
        field: normalized[alias]
        for field, aliases in HEADER_ALIASES.items()
        for alias in aliases
        if alias in normalized
    }


def parse_upload(
    filename: str, content: bytes
) -> tuple[list[str], list[dict[str, str]]]:
    if not content:
        raise ImportFileError("The uploaded file is empty.")
    if len(content) > MAX_IMPORT_BYTES:
        raise ImportFileError("The uploaded file exceeds the 10 MiB limit.")
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix == "csv":
        text = None
        for encoding in ("utf-8-sig", "cp1256", "cp1252", "latin-1"):
            try:
                text = content.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ImportFileError("CSV encoding is not supported.")
        sample = text[:4096]
        first_line = next((line for line in sample.splitlines() if line.strip()), "")
        delimiter = max((",", ";", "\t", "|"), key=first_line.count)
        headers = []
        records = []
        for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
            row = [cell.strip().lstrip("\ufeff") for cell in row]
            if not any(row):
                continue
            if not headers:
                headers = row
                if not any(headers):
                    raise ImportFileError("The uploaded file has no header row.")
                if len(headers) > MAX_IMPORT_COLUMNS:
                    raise ImportFileError(
                        f"The uploaded file exceeds the {MAX_IMPORT_COLUMNS}-column limit."
                    )
                _ensure_unique_headers(headers)
                continue
            if len(records) >= MAX_IMPORT_ROWS:
                raise ImportFileError(
                    f"The file exceeds the {MAX_IMPORT_ROWS} row limit."
                )
            records.append(
                dict(zip(headers, row + [""] * max(0, len(headers) - len(row))))
            )
        if not headers:
            raise ImportFileError("The uploaded file has no header or data rows.")
    elif suffix in {"xlsx", "xlsm"}:
        workbook = None
        try:
            from openpyxl import load_workbook

            workbook = load_workbook(
                io.BytesIO(content), read_only=True, data_only=True
            )
            sheet = workbook.active
            values = iter(sheet.iter_rows(values_only=True))
            header_values = next(values, None)
            if header_values is None:
                raise ImportFileError("The uploaded file has no header or data rows.")
            headers = [_excel_text(value) for value in header_values]
            if len(headers) > MAX_IMPORT_COLUMNS:
                raise ImportFileError(
                    f"The uploaded file exceeds the {MAX_IMPORT_COLUMNS}-column limit."
                )
            _ensure_unique_headers(headers)
            records = []
            for row in values:
                if len(records) >= MAX_IMPORT_ROWS:
                    raise ImportFileError(
                        f"The file exceeds the {MAX_IMPORT_ROWS} row limit."
                    )
                records.append(
                    dict(
                        zip(
                            headers,
                            [_excel_text(value) for value in row] + [""] * len(headers),
                        )
                    )
                )
        except ImportFileError:
            raise
        except Exception as exc:
            raise ImportFileError("The Excel file is invalid or unreadable.") from exc
        finally:
            if workbook is not None:
                workbook.close()
    else:
        raise ImportFileError("Unsupported file format. Upload CSV or XLSX.")
    if len(records) > MAX_IMPORT_ROWS:
        raise ImportFileError(f"The file exceeds the {MAX_IMPORT_ROWS} row limit.")
    return headers, records


def _excel_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value).strip()


def _date(value: str) -> date:
    return date.fromisoformat(value.strip())


def _amount(value: str) -> Decimal:
    return Decimal(value.strip().replace(",", ""))


def preview_records(
    headers: list[str],
    rows: list[dict[str, str]],
    mapping: dict[str, str],
    report_date: date,
    external_payments: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    unknown = [
        header for header in headers if header and header not in mapping.values()
    ]
    problems = []
    mapped = []
    seen: set[str] = set()
    invoices: list[InvoiceInput] = []
    payments: list[PaymentInput] = []
    customer_keys: dict[str, str] = {}
    sales_reps: dict[str, str] = {}
    conflict_customers: set[str] = set()
    mapped_source_headers: set[str] = set()
    for field in mapping:
        if field not in ALLOWED_FIELDS:
            problems.append(
                {"row": 0, "field": field, "reason": "Unknown target field."}
            )
            continue
        header = mapping[field]
        if header not in headers:
            problems.append(
                {
                    "row": 0,
                    "field": field,
                    "reason": "Mapped source column is not present in the file.",
                }
            )
        elif header in mapped_source_headers:
            problems.append(
                {
                    "row": 0,
                    "field": field,
                    "reason": "A source column cannot be mapped to multiple fields.",
                }
            )
        else:
            mapped_source_headers.add(header)
    for field in REQUIRED_FIELDS:
        if field not in mapping:
            problems.append(
                {"row": 0, "field": field, "reason": "Required field is not mapped."}
            )
    for index, raw in enumerate(rows, start=2):
        row = {
            field: raw.get(header, "").strip()
            for field, header in mapping.items()
            if field in ALLOWED_FIELDS
        }
        if not any(row.values()):
            continue
        mapped.append({"row": index, **row})
        number = row.get("invoice_number", "").strip()
        if number and number in seen:
            problems.append(
                {
                    "row": index,
                    "field": "invoice_number",
                    "reason": f"Duplicate invoice number: {number}.",
                }
            )
            continue
        if number:
            seen.add(number)
        try:
            missing = [field for field in REQUIRED_FIELDS if not row.get(field)]
            if missing:
                for field in missing:
                    problems.append(
                        {
                            "row": index,
                            "field": field,
                            "reason": "Required value is missing.",
                        }
                    )
                continue
            customer = row["customer_name"].strip()
            number = row["invoice_number"].strip()
            invoice_date = _date(row["invoice_date"])
            due_date = _date(row["due_date"])
            amount = _amount(row["invoice_amount"])
            if not customer or not number:
                raise ValueError("Customer name and invoice number must not be blank.")
            if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
                raise ValueError(
                    "Invoice amount must be positive with at most two fractional digits."
                )
            if due_date < invoice_date:
                raise ValueError("Due date cannot precede invoice date.")
            customer_keys[customer.casefold()] = customer
            sales_rep = row.get("sales_rep", "").strip()
            if sales_rep:
                previous = sales_reps.setdefault(customer.casefold(), sales_rep)
                if previous != sales_rep:
                    conflict_customers.add(customer.casefold())
            invoices.append(
                InvoiceInput(customer, number, invoice_date, due_date, amount, "open")
            )
            if row.get("paid_amount") or row.get("payment_date"):
                if not row.get("paid_amount") or not row.get("payment_date"):
                    raise ValueError(
                        "Payment amount and payment date must both be provided."
                    )
                payment_date = _date(row["payment_date"])
                paid = _amount(row["paid_amount"])
                if not paid.is_finite() or paid <= 0 or paid.as_tuple().exponent < -2:
                    raise ValueError(
                        "Payment amount must be positive with at most two fractional digits."
                    )
                if payment_date < invoice_date:
                    raise ValueError("Payment date cannot precede invoice date.")
                payments.append(PaymentInput(customer, number, payment_date, paid))
        except (ValueError, InvalidOperation, ReceivablesValidationError) as exc:
            problems.append(
                {
                    "row": index,
                    "field": "record",
                    "reason": str(exc) or "Invalid value.",
                }
            )
    invoice_by_number = {invoice.invoice_number: invoice for invoice in invoices}
    for external in external_payments or []:
        invoice = invoice_by_number.get(external["invoice_number"])
        if invoice is None:
            continue
        payments.append(
            PaymentInput(
                invoice.customer_id,
                invoice.invoice_number,
                date.fromisoformat(external["payment_date"]),
                Decimal(external["amount"]),
            )
        )
    try:
        receivables = calculate_receivables(
            invoices=invoices,
            payments=payments,
            report_date=report_date,
            period_start=report_date,
            period_end=report_date,
            opening_ar=None,
        )
    except (ReceivablesValidationError, ValueError) as exc:
        problems.append({"row": 0, "field": "record", "reason": str(exc)})
    warnings = [
        {"field": "columns", "reason": f"Unmapped source column: {header}"}
        for header in unknown
    ]
    warnings.extend(
        {
            "field": "sales_rep",
            "reason": f"Customer {customer_keys[key]} has different sales representatives; the last valid row will be kept.",
        }
        for key in sorted(conflict_customers)
    )
    valid = max(
        0, len(mapped) - len({item["row"] for item in problems if item["row"] > 0})
    )
    return {
        "row_count": len(rows),
        "valid_rows": valid,
        "error_rows": len({item["row"] for item in problems if item["row"] > 0}),
        "errors": problems,
        "warnings": warnings,
        "mapped_rows": mapped,
        "summary": {
            "customers": len(customer_keys),
            "invoices": len(invoices),
            "payments": len(payments),
            "outstanding_balance": str(receivables.total_outstanding)
            if "receivables" in locals()
            else None,
        },
    }


def preview_payment_file(
    headers: list[str],
    rows: list[dict[str, str]],
    mapping: dict[str, str],
    invoice_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Map and validate a separate payment export against staged invoices."""
    required = {"invoice_number", "payment_date", "amount"}
    errors: list[dict[str, Any]] = []
    for field in required - mapping.keys():
        errors.append(
            {
                "row": 0,
                "field": field,
                "reason": "Required payment field is not mapped.",
            }
        )
    if set(mapping) - required:
        errors.append(
            {
                "row": 0,
                "field": "mapping",
                "reason": "Only invoice_number, payment_date, and amount can be mapped from a payments file.",
            }
        )
    mapped_source_headers: set[str] = set()
    for field, header in mapping.items():
        if header not in headers:
            errors.append(
                {
                    "row": 0,
                    "field": field,
                    "reason": "Mapped payment column is not present in the file.",
                }
            )
        elif header in mapped_source_headers:
            errors.append(
                {
                    "row": 0,
                    "field": field,
                    "reason": "A payment source column cannot be mapped to multiple fields.",
                }
            )
        else:
            mapped_source_headers.add(header)
    invoices = {
        str(row.get("invoice_number", "")).strip(): row
        for row in invoice_rows
        if row.get("invoice_number")
    }
    mapped: list[dict[str, Any]] = []
    for index, raw in enumerate(rows, start=2):
        item = {
            field: raw.get(header, "").strip()
            for field, header in mapping.items()
            if field in required
        }
        if not any(item.values()):
            continue
        item["row"] = index
        mapped.append(item)
        try:
            missing = required - {field for field in required if item.get(field)}
            if missing:
                raise ValueError(
                    f"Missing payment fields: {', '.join(sorted(missing))}."
                )
            invoice_number = item["invoice_number"].strip()
            invoice = invoices.get(invoice_number)
            if invoice is None:
                raise ValueError(f"Unknown invoice reference: {invoice_number}.")
            payment_date = date.fromisoformat(item["payment_date"])
            invoice_date = date.fromisoformat(invoice["invoice_date"])
            amount = Decimal(item["amount"].replace(",", ""))
            if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
                raise ValueError(
                    "Payment amount must be positive with at most two fractional digits."
                )
            if payment_date < invoice_date:
                raise ValueError("Payment date cannot precede invoice date.")
            item["payment_date"] = payment_date.isoformat()
            item["amount"] = str(amount)
            item["customer_name"] = invoice["customer_name"]
        except (ValueError, InvalidOperation) as exc:
            errors.append({"row": index, "field": "payment", "reason": str(exc)})
    unknown = [
        header for header in headers if header and header not in mapping.values()
    ]
    warnings = [
        {"field": "columns", "reason": f"Unmapped payment column: {header}"}
        for header in unknown
    ]
    return {
        "row_count": len(rows),
        "mapped_payments": mapped,
        "errors": errors,
        "warnings": warnings,
    }


def encode_preview(payload: dict[str, Any]) -> str:
    from datetime import datetime, timedelta, timezone
    import jwt
    from core.config import get_auth_secret_key

    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "kind": "data-import-preview",
            "iat": now,
            "exp": now + timedelta(minutes=30),
            "data": payload,
        },
        get_auth_secret_key(),
        algorithm="HS256",
    )


def decode_preview(token: str) -> dict[str, Any]:
    import jwt
    from core.config import get_auth_secret_key

    try:
        payload = jwt.decode(token, get_auth_secret_key(), algorithms=["HS256"])
    except jwt.PyJWTError as exc:
        raise ImportFileError("Preview token is invalid or expired.") from exc
    if payload.get("kind") != "data-import-preview":
        raise ImportFileError("Preview token is invalid.")
    return payload["data"]
