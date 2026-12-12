from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import tempfile
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import uuid4

from core.receivables import (
    InvoiceInput,
    PaymentInput,
    ReceivablesValidationError,
    calculate_receivables,
)

MAX_IMPORT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_ROWS = 10_000
MAX_IMPORT_COLUMNS = 100
MAX_NUMERIC_14_2 = Decimal("1000000000000")
PREVIEW_TTL_SECONDS = 1800
REQUIRED_FIELDS = (
    "customer_name",
    "invoice_number",
    "invoice_date",
    "due_date",
    "invoice_amount",
)
ALLOWED_FIELDS = frozenset(
    (
        *REQUIRED_FIELDS,
        "paid_amount",
        "payment_date",
        "sales_rep",
        "payment_terms",
        "phone",
        "email",
        "status",
    )
)
ALLOWED_INVOICE_STATUSES = frozenset({"open", "paid", "disputed"})
HEADER_ALIASES = {
    "customer_name": {
        "customer",
        "customername",
        "client",
        "clientname",
        "debtor",
        "company",
        "companyname",
        "اسمالعميل",
        "العميل",
        "اسمالشركة",
        "الشركة",
        "المدين",
    },
    "invoice_number": {
        "invoicenumber",
        "invoiceno",
        "invoiceref",
        "invoicereference",
        "reference",
        "ref",
        "documentnumber",
        "رقمالفاتورة",
        "الفاتورة",
        "المرجع",
        "رقمالمستند",
    },
    "invoice_date": {
        "invoicedate",
        "issuedate",
        "issued",
        "dateissued",
        "تاريخالفاتورة",
        "تاريخالإصدار",
        "تاريخالاصدار",
    },
    "due_date": {
        "duedate",
        "paymentduedate",
        "settlementdue",
        "تاريخالاستحقاق",
        "الاستحقاق",
        "تاريخالسدادالمستحق",
    },
    "invoice_amount": {
        "invoiceamount",
        "amount",
        "total",
        "invoicetotal",
        "nettotal",
        "قيمةالفاتورة",
        "مبلغالفاتورة",
        "المبلغ",
        "الإجمالي",
        "الاجمالي",
    },
    "paid_amount": {
        "paidamount",
        "amountpaid",
        "paymentamount",
        "المبلغالمسدد",
        "المبلغالمدفوع",
        "المدفوع",
        "المسدد",
        "قيمةالسداد",
    },
    "payment_date": {
        "paymentdate",
        "datepaid",
        "paidon",
        "تاريخالسداد",
        "تاريخالدفع",
    },
    "sales_rep": {
        "salesrep",
        "salesperson",
        "accountmanager",
        "مندوبالمبيعات",
        "المندوب",
        "مسؤولالحساب",
        "مسئولالحساب",
    },
    "payment_terms": {
        "paymentterms",
        "terms",
        "creditterms",
        "شروطالسداد",
        "شروطالدفع",
        "شروطالائتمان",
    },
    "phone": {
        "phone",
        "phonenumber",
        "mobile",
        "telephone",
        "tel",
        "contactphone",
        "الهاتف",
        "رقمالهاتف",
        "الموبايل",
        "الجوال",
        "التليفون",
    },
    "email": {
        "email",
        "emailaddress",
        "contactemail",
        "mail",
        "البريدالإلكتروني",
        "البريدالالكتروني",
        "الإيميل",
        "الايميل",
    },
    "status": {
        "status",
        "invoicestatus",
        "state",
        "الحالة",
        "حالةالفاتورة",
    },
}

_CURRENCY_PREFIX_RE = re.compile(
    r"^(?:EGP|L\.E\.|LE|ج\.م\.|ج\.م|جنيه|جنية)\s*",
    re.IGNORECASE,
)
_CURRENCY_SUFFIX_RE = re.compile(
    r"\s*(?:EGP|L\.E\.|LE|ج\.م\.|ج\.م|جنيه|جنية)$",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SLASH_DATE_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4})$")
_DASH_DATE_RE = re.compile(r"^(\d{1,2})-(\d{1,2})-(\d{4})$")
_PREVIEW_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_ARABIC_DIACRITICS_RE = re.compile(r"[\u064b-\u065f\u0670\u0640]")
_ARABIC_CHAR_MAP = str.maketrans(
    {
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "ٱ": "ا",
        "ى": "ي",
        "ة": "ه",
    }
)
_WHITESPACE_RE = re.compile(r"\s+")


class ImportFileError(ValueError):
    pass


class ImportPreviewAlreadyConfirmedError(ImportFileError):
    """Raised when an already-confirmed preview token is replayed."""


def clean_customer_display_name(name: str) -> str:
    """Normalize irregular whitespace while preserving the customer's display spelling."""
    return _WHITESPACE_RE.sub(" ", unicodedata.normalize("NFC", name)).strip()


def normalize_customer_name_key(name: str) -> str:
    """Normalize Arabic/Latin customer names for duplicate-safe import matching.

    Collapses whitespace, strips Arabic diacritics and tatweel, unifies common
    Arabic orthographic variants (أ/إ/آ/ٱ -> ا, ى -> ي, ة -> ه), and casefolds.
    """
    cleaned = clean_customer_display_name(name)
    stripped = _ARABIC_DIACRITICS_RE.sub("", cleaned)
    return stripped.translate(_ARABIC_CHAR_MAP).casefold()


class SourceRow(dict[str, str]):
    """Row dictionary carrying its original 1-based physical source line/row number."""

    def __init__(
        self,
        *args: Any,
        source_row: int | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.source_row = source_row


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
        if b"\x00" in content:
            raise ImportFileError(
                "CSV file contains unsupported null bytes or binary data."
            )
        if content.startswith(b"\xef\xbb\xbf"):
            content = content[3:]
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
        headers: list[str] = []
        records: list[dict[str, str]] = []
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
        try:
            while True:
                start_line = reader.line_num + 1
                try:
                    raw_row = next(reader)
                except StopIteration:
                    break
                row = [cell.strip().lstrip("\ufeff") for cell in raw_row]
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
                    SourceRow(
                        zip(headers, row + [""] * max(0, len(headers) - len(row))),
                        source_row=start_line,
                    )
                )
        except csv.Error as exc:
            raise ImportFileError(
                "The CSV file is malformed or contains an oversized field."
            ) from exc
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
            headers = []
            records = []
            for excel_row_num, raw_values in enumerate(
                sheet.iter_rows(values_only=True), start=1
            ):
                cells = [_excel_text(value) for value in raw_values]
                if not any(cells):
                    continue
                if not headers:
                    while cells and cells[-1] == "":
                        cells.pop()
                    if not cells:
                        continue
                    headers = cells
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
                padded = cells + [""] * max(0, len(headers) - len(cells))
                records.append(
                    SourceRow(
                        zip(headers, padded[: len(headers)]),
                        source_row=excel_row_num,
                    )
                )
            if not headers:
                raise ImportFileError("The uploaded file has no header or data rows.")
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
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        normalized = Decimal(f"{value:.15g}")
        if normalized == 0:
            return "0"
        return format(normalized, "f")
    return str(value).strip()


def _date(value: str) -> date:
    cleaned = value.strip()
    if _ISO_DATE_RE.fullmatch(cleaned):
        return date.fromisoformat(cleaned)
    for pattern in (_SLASH_DATE_RE, _DASH_DATE_RE):
        match = pattern.fullmatch(cleaned)
        if match:
            first, second, year = (
                int(match.group(1)),
                int(match.group(2)),
                int(match.group(3)),
            )
            if 1 <= second <= 12:
                return date(year, second, first)
            if 1 <= first <= 12:
                return date(year, first, second)
            raise ValueError(f"Invalid date: {cleaned}")
    raise ValueError(f"Invalid date: {cleaned}")


def _amount(value: str) -> Decimal:
    cleaned = value.strip()
    cleaned = _CURRENCY_PREFIX_RE.sub("", cleaned)
    cleaned = _CURRENCY_SUFFIX_RE.sub("", cleaned)
    cleaned = cleaned.strip().replace(",", "")
    if not cleaned:
        raise InvalidOperation("Amount is empty.")
    return Decimal(cleaned)


def _validate_money(amount: Decimal, label: str) -> None:
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
        raise ValueError(
            f"{label} must be positive with at most two fractional digits."
        )
    if amount >= MAX_NUMERIC_14_2:
        raise ValueError(f"{label} exceeds the supported NUMERIC(14,2) limit.")


def _canonical_decimal(amount: Decimal) -> str:
    return format(amount, "f")


def _row_number(
    raw: dict[str, str], position: int, row_numbers: list[int] | None
) -> int:
    if row_numbers is not None and position < len(row_numbers):
        return row_numbers[position]
    source_row = getattr(raw, "source_row", None)
    if isinstance(source_row, int) and source_row >= 2:
        return source_row
    return position + 2


def preview_records(
    headers: list[str],
    rows: list[dict[str, str]],
    mapping: dict[str, str],
    report_date: date,
    external_payments: list[dict[str, str]] | None = None,
    *,
    existing_invoice_numbers: set[str] | frozenset[str] | None = None,
    row_numbers: list[int] | None = None,
) -> dict[str, Any]:
    unknown = [
        header for header in headers if header and header not in mapping.values()
    ]
    problems: list[dict[str, Any]] = []
    mapped: list[dict[str, Any]] = []
    seen: set[str] = set()
    invoices: list[InvoiceInput] = []
    payments: list[PaymentInput] = []
    customer_keys: dict[str, str] = {}
    sales_reps: dict[str, str] = {}
    conflict_customers: set[str] = set()
    mapped_source_headers: set[str] = set()
    invoice_row_by_number: dict[str, int] = {}
    paid_total_by_invoice: dict[str, Decimal] = {}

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

    for position, raw in enumerate(rows):
        index = _row_number(raw, position, row_numbers)
        row = {
            field: raw.get(header, "").strip()
            for field, header in mapping.items()
            if field in ALLOWED_FIELDS
        }
        if not any(row.values()):
            continue
        mapped_entry: dict[str, Any] = {"row": index, **row}
        mapped.append(mapped_entry)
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
        if number and existing_invoice_numbers and number in existing_invoice_numbers:
            problems.append(
                {
                    "row": index,
                    "field": "invoice_number",
                    "reason": f"Invoice {number} already exists for this tenant.",
                }
            )
            continue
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
            customer = clean_customer_display_name(row["customer_name"])
            customer_key = normalize_customer_name_key(customer)
            number = row["invoice_number"].strip()
            invoice_date = _date(row["invoice_date"])
            due_date = _date(row["due_date"])
            amount = _amount(row["invoice_amount"])
            if not customer or not number:
                raise ValueError("Customer name and invoice number must not be blank.")
            _validate_money(amount, "Invoice amount")
            if due_date < invoice_date:
                raise ValueError("Due date cannot precede invoice date.")

            normalized_status: str | None = None
            raw_status = row.get("status", "").strip()
            if raw_status:
                normalized_status = raw_status.lower()
                if normalized_status not in ALLOWED_INVOICE_STATUSES:
                    raise ValueError(
                        "Invoice status must be one of: open, paid, disputed."
                    )

            inline_payment: PaymentInput | None = None
            payment_date: date | None = None
            paid: Decimal | None = None
            if row.get("paid_amount") or row.get("payment_date"):
                if not row.get("paid_amount") or not row.get("payment_date"):
                    raise ValueError(
                        "Payment amount and payment date must both be provided."
                    )
                payment_date = _date(row["payment_date"])
                paid = _amount(row["paid_amount"])
                _validate_money(paid, "Payment amount")
                if payment_date < invoice_date:
                    raise ValueError("Payment date cannot precede invoice date.")
                canonical_customer = customer_keys.get(customer_key, customer)
                inline_payment = PaymentInput(
                    canonical_customer, number, payment_date, paid
                )

            # Row passed every validation; normalize stored values and commit to summary.
            mapped_entry["customer_name"] = customer
            mapped_entry["invoice_number"] = number
            mapped_entry["invoice_date"] = invoice_date.isoformat()
            mapped_entry["due_date"] = due_date.isoformat()
            mapped_entry["invoice_amount"] = _canonical_decimal(amount)
            if normalized_status is not None:
                mapped_entry["status"] = normalized_status
            if paid is not None and payment_date is not None:
                mapped_entry["paid_amount"] = _canonical_decimal(paid)
                mapped_entry["payment_date"] = payment_date.isoformat()

            canonical_customer = customer_keys.setdefault(customer_key, customer)
            sales_rep = row.get("sales_rep", "").strip()
            if sales_rep:
                previous = sales_reps.setdefault(customer_key, sales_rep)
                if previous != sales_rep:
                    conflict_customers.add(customer_key)
            invoices.append(
                InvoiceInput(
                    canonical_customer,
                    number,
                    invoice_date,
                    due_date,
                    amount,
                    normalized_status or "open",
                )
            )
            invoice_row_by_number[number] = index
            paid_total_by_invoice[number] = paid if paid is not None else Decimal("0")
            if inline_payment is not None:
                payments.append(inline_payment)
        except (ValueError, InvalidOperation, ReceivablesValidationError) as exc:
            problems.append(
                {
                    "row": index,
                    "field": "record",
                    "reason": str(exc) or "Invalid value.",
                }
            )

    invoice_by_number = {invoice.invoice_number: invoice for invoice in invoices}
    overflowed_invoices: set[str] = set()
    external_payment_inputs: list[PaymentInput] = []
    for external in external_payments or []:
        number = str(external.get("invoice_number", "")).strip()
        invoice = invoice_by_number.get(number)
        if invoice is None or number in overflowed_invoices:
            continue
        ext_amount = _amount(str(external["amount"]))
        ext_date = _date(str(external["payment_date"]))
        new_total = paid_total_by_invoice.get(number, Decimal("0")) + ext_amount
        if new_total >= MAX_NUMERIC_14_2:
            overflowed_invoices.add(number)
            problems.append(
                {
                    "row": invoice_row_by_number[number],
                    "field": "paid_amount",
                    "reason": "Total payments for this invoice exceed the supported NUMERIC(14,2) limit.",
                }
            )
            continue
        paid_total_by_invoice[number] = new_total
        external_payment_inputs.append(
            PaymentInput(
                invoice.customer_id,
                invoice.invoice_number,
                ext_date,
                ext_amount,
            )
        )

    if overflowed_invoices:
        invoices = [
            inv for inv in invoices if inv.invoice_number not in overflowed_invoices
        ]
        payments = [
            pay for pay in payments if pay.invoice_number not in overflowed_invoices
        ]
        external_payment_inputs = [
            pay
            for pay in external_payment_inputs
            if pay.invoice_number not in overflowed_invoices
        ]
        remaining_customers = {
            normalize_customer_name_key(inv.customer_id) for inv in invoices
        }
        customer_keys = {
            key: name
            for key, name in customer_keys.items()
            if key in remaining_customers
        }

    payments.extend(external_payment_inputs)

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
        if key in customer_keys
    )
    warnings.extend(
        {
            "field": "status",
            "reason": (
                f"Invoice {invoice.invoice_number} is marked 'paid' without payments "
                "covering the full invoice amount; balances are derived from payment "
                "records so it will still show an open balance until payments are imported."
            ),
        }
        for invoice in invoices
        if invoice.status == "paid"
        and paid_total_by_invoice.get(invoice.invoice_number, Decimal("0"))
        < invoice.amount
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
    *,
    row_numbers: list[int] | None = None,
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
    cumulative_paid: dict[str, Decimal] = {}
    for number, inv_row in invoices.items():
        raw_inline = str(inv_row.get("paid_amount", "")).strip()
        if raw_inline:
            try:
                cumulative_paid[number] = _amount(raw_inline)
            except InvalidOperation:
                cumulative_paid[number] = Decimal("0")
        else:
            cumulative_paid[number] = Decimal("0")

    mapped: list[dict[str, Any]] = []
    for position, raw in enumerate(rows):
        index = _row_number(raw, position, row_numbers)
        item: dict[str, Any] = {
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
            payment_date = _date(item["payment_date"])
            invoice_date = _date(invoice["invoice_date"])
            amount = _amount(item["amount"])
            _validate_money(amount, "Payment amount")
            if payment_date < invoice_date:
                raise ValueError("Payment date cannot precede invoice date.")
            new_total = cumulative_paid.get(invoice_number, Decimal("0")) + amount
            if new_total >= MAX_NUMERIC_14_2:
                raise ValueError(
                    "Total payments for this invoice exceed the supported NUMERIC(14,2) limit."
                )
            cumulative_paid[invoice_number] = new_total
            item["payment_date"] = payment_date.isoformat()
            item["amount"] = _canonical_decimal(amount)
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


def _preview_staging_dir() -> Path:
    directory = Path(tempfile.gettempdir()) / "tahseel_import_previews"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    return directory


def _cleanup_expired_previews(directory: Path, now_ts: float) -> None:
    try:
        entries = list(directory.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry.suffix not in {".json", ".tmp"}:
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        if now_ts - stat.st_mtime > PREVIEW_TTL_SECONDS + 60:
            try:
                entry.unlink(missing_ok=True)
            except OSError:
                pass


def _write_staged_record(
    staging_dir: Path, preview_id: str, record: dict[str, Any]
) -> None:
    target_path = staging_dir / f"{preview_id}.json"
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=staging_dir,
            prefix=f".{preview_id}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = handle.name
            os.chmod(tmp_path, 0o600)
            json.dump(record, handle, ensure_ascii=False)
        os.replace(tmp_path, target_path)
    except OSError as exc:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise ImportFileError("Unable to stage import preview.") from exc


def _decode_preview_claims(token: str) -> tuple[dict[str, Any], str]:
    import jwt

    from core.config import get_auth_secret_key

    try:
        claims = jwt.decode(
            token,
            get_auth_secret_key(),
            algorithms=["HS256"],
            options={"require": ["exp", "iat"]},
        )
    except jwt.PyJWTError as exc:
        raise ImportFileError("Preview token is invalid or expired.") from exc
    if claims.get("kind") != "data-import-preview":
        raise ImportFileError("Preview token is invalid.")
    preview_id = claims.get("preview_id")
    if not isinstance(preview_id, str) or not _PREVIEW_ID_RE.fullmatch(preview_id):
        raise ImportFileError("Preview token is invalid.")
    return claims, preview_id


def encode_preview(payload: dict[str, Any]) -> str:
    import jwt

    from core.config import get_auth_secret_key

    now = datetime.now(timezone.utc)
    exp = now + timedelta(seconds=PREVIEW_TTL_SECONDS)
    preview_id = uuid4().hex
    staging_dir = _preview_staging_dir()
    _cleanup_expired_previews(staging_dir, time.time())

    tenant_id = (
        str(payload["tenant_id"]) if payload.get("tenant_id") is not None else None
    )
    user_id = str(payload["user_id"]) if payload.get("user_id") is not None else None
    staged_record = {
        "exp": int(exp.timestamp()),
        "tenant_id": tenant_id,
        "user_id": user_id,
        "data": payload,
    }
    _write_staged_record(staging_dir, preview_id, staged_record)

    claims: dict[str, Any] = {
        "kind": "data-import-preview",
        "preview_id": preview_id,
        "iat": now,
        "exp": exp,
    }
    if tenant_id is not None:
        claims["tenant_id"] = tenant_id
    if user_id is not None:
        claims["user_id"] = user_id

    return jwt.encode(
        claims,
        get_auth_secret_key(),
        algorithm="HS256",
    )


def consume_preview(token: str) -> None:
    """Purge staged PII from disk and mark the preview token as consumed."""
    claims, preview_id = _decode_preview_claims(token)
    staging_dir = _preview_staging_dir()
    tombstone = {
        "consumed": True,
        "exp": claims.get("exp"),
        "tenant_id": claims.get("tenant_id"),
        "user_id": claims.get("user_id"),
    }
    _write_staged_record(staging_dir, preview_id, tombstone)


def decode_preview(token: str) -> dict[str, Any]:
    claims, preview_id = _decode_preview_claims(token)
    staging_dir = _preview_staging_dir()
    _cleanup_expired_previews(staging_dir, time.time())
    target_path = staging_dir / f"{preview_id}.json"
    try:
        raw_text = target_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ImportFileError("Preview token is invalid or expired.") from exc
    try:
        staged = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        try:
            target_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ImportFileError("Preview token is invalid or expired.") from exc
    if not isinstance(staged, dict):
        raise ImportFileError("Preview token is invalid or expired.")
    exp_ts = staged.get("exp")
    if isinstance(exp_ts, (int, float)) and time.time() > exp_ts:
        try:
            target_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise ImportFileError("Preview token is invalid or expired.")
    if staged.get("tenant_id") != claims.get("tenant_id") or staged.get(
        "user_id"
    ) != claims.get("user_id"):
        raise ImportFileError("Preview token is invalid.")
    if staged.get("consumed") is True:
        raise ImportPreviewAlreadyConfirmedError(
            "This import preview has already been confirmed."
        )
    if not isinstance(staged.get("data"), dict):
        raise ImportFileError("Preview token is invalid or expired.")
    return staged["data"]
