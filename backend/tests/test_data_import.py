from __future__ import annotations

from datetime import date
from io import BytesIO

import pytest
from openpyxl import Workbook

from services.data_import import (
    ImportFileError,
    parse_upload,
    preview_payment_file,
    preview_records,
    suggest_mapping,
)


def test_parse_csv_utf8_bom_and_messy_rows() -> None:
    headers, rows = parse_upload(
        "messy.csv", b"\xef\xbb\xbfClient;Ref;Date\r\n Acme ; A-1 ;2026-11-01\r\n\r\n"
    )
    assert headers == ["Client", "Ref", "Date"]
    assert rows == [{"Client": "Acme", "Ref": "A-1", "Date": "2026-11-01"}]


def test_parse_valid_excel() -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Client", "Ref"])
    sheet.append(["Synthetic Co", "INV-1"])
    stream = BytesIO()
    workbook.save(stream)
    headers, rows = parse_upload("receivables.xlsx", stream.getvalue())
    assert headers == ["Client", "Ref"]
    assert rows[0]["Ref"] == "INV-1"


def test_parse_csv_rejects_more_than_maximum_columns() -> None:
    headers = ",".join(f"Column {index}" for index in range(101))

    with pytest.raises(ImportFileError, match="100-column limit"):
        parse_upload("wide.csv", f"{headers}\n".encode())


def test_parse_csv_rejects_duplicate_headers_before_rows_are_mapped() -> None:
    with pytest.raises(ImportFileError) as error:
        parse_upload(
            "duplicate.csv",
            b"Client, Client \nFirst value,Second value\n",
        )

    assert str(error.value) == (
        "Duplicate source headers are not supported. "
        "Rename repeated column names and upload the file again."
    )


def test_parse_excel_rejects_duplicate_headers_before_rows_are_mapped() -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Client", "Client"])
    sheet.append(["First value", "Second value"])
    stream = BytesIO()
    workbook.save(stream)

    with pytest.raises(ImportFileError) as error:
        parse_upload("duplicate.xlsx", stream.getvalue())

    assert str(error.value) == (
        "Duplicate source headers are not supported. "
        "Rename repeated column names and upload the file again."
    )


def test_parse_excel_native_dates_as_iso_dates() -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Client", "Invoice Date", "Due Date"])
    sheet.append(["Synthetic Co", date(2026, 11, 1), date(2026, 12, 1)])
    stream = BytesIO()
    workbook.save(stream)

    headers, rows = parse_upload("receivables.xlsx", stream.getvalue())

    assert headers == ["Client", "Invoice Date", "Due Date"]
    assert rows == [
        {
            "Client": "Synthetic Co",
            "Invoice Date": "2026-11-01",
            "Due Date": "2026-12-01",
        }
    ]


@pytest.mark.parametrize("filename,data", [("rows.pdf", b"abc"), ("empty.csv", b"")])
def test_reject_unsupported_or_empty_file(filename: str, data: bytes) -> None:
    with pytest.raises(ImportFileError):
        parse_upload(filename, data)


def test_mapping_reports_missing_required_and_unknown_headers() -> None:
    preview = preview_records(
        ["Client", "custom"],
        [{"Client": "A", "custom": "x"}],
        {"customer_name": "Client"},
        date(2026, 12, 1),
    )
    assert {e["field"] for e in preview["errors"] if e["row"] == 0} == {
        "invoice_number",
        "invoice_date",
        "due_date",
        "invoice_amount",
    }
    assert preview["warnings"]


def test_mapping_rejects_duplicate_source_column_assignments() -> None:
    preview = preview_records(
        ["Client", "Amount"],
        [{"Client": "Synthetic Co", "Amount": "100"}],
        {
            "customer_name": "Client",
            "invoice_number": "Client",
            "invoice_date": "missing",
            "due_date": "missing",
            "invoice_amount": "Amount",
        },
        date(2026, 12, 1),
    )

    global_errors = [error for error in preview["errors"] if error["row"] == 0]
    assert any(
        error["reason"] == "A source column cannot be mapped to multiple fields."
        for error in global_errors
    )
    assert any(
        error["reason"] == "Mapped source column is not present in the file."
        for error in global_errors
    )


def test_payment_mapping_rejects_duplicate_source_column_assignments() -> None:
    preview = preview_payment_file(
        ["Reference", "Date"],
        [],
        {
            "invoice_number": "Reference",
            "payment_date": "Date",
            "amount": "Date",
        },
        [],
    )

    assert any(
        error["reason"]
        == "A payment source column cannot be mapped to multiple fields."
        for error in preview["errors"]
    )


def test_mapping_and_duplicate_due_date_amount_validation() -> None:
    headers = ["Client", "Reference", "Issued", "Due", "Value"]
    mapping = {
        "customer_name": "Client",
        "invoice_number": "Reference",
        "invoice_date": "Issued",
        "due_date": "Due",
        "invoice_amount": "Value",
    }
    rows = [
        dict(zip(headers, ["Acme", "INV-1", "2026-11-01", "", "100"])),
        dict(zip(headers, ["Acme", "INV-2", "bad-date", "2026-12-01", "nope"])),
        dict(zip(headers, ["Other", "INV-1", "2026-11-02", "2026-12-01", "50"])),
    ]
    preview = preview_records(headers, rows, mapping, date(2026, 12, 1))
    assert preview["error_rows"] == 3
    assert any("Duplicate invoice number" in e["reason"] for e in preview["errors"])
    assert any(e["field"] == "due_date" for e in preview["errors"])
    assert any(e["field"] == "record" for e in preview["errors"])


def test_partial_payment_uses_receivables_engine_balance() -> None:
    headers = ["Client", "Reference", "Issued", "Due", "Value", "Paid", "Paid On"]
    mapping = {
        "customer_name": "Client",
        "invoice_number": "Reference",
        "invoice_date": "Issued",
        "due_date": "Due",
        "invoice_amount": "Value",
        "paid_amount": "Paid",
        "payment_date": "Paid On",
    }
    row = dict(
        zip(
            headers,
            [
                "Acme",
                "INV-3",
                "2026-11-01",
                "2026-12-05",
                "10000",
                "4000",
                "2026-11-20",
            ],
        )
    )
    preview = preview_records(headers, [row], mapping, date(2026, 12, 1))
    assert preview["summary"] == {
        "customers": 1,
        "invoices": 1,
        "payments": 1,
        "outstanding_balance": "6000",
    }
    assert preview["valid_rows"] == 1
    assert preview["summary"]["outstanding_balance"] == "6000"


@pytest.mark.parametrize("value", ["0", "-4", "2.345", "not-money"])
def test_reject_invalid_invoice_amounts(value: str) -> None:
    headers = ["Client", "Reference", "Issued", "Due", "Value"]
    mapping = {
        "customer_name": "Client",
        "invoice_number": "Reference",
        "invoice_date": "Issued",
        "due_date": "Due",
        "invoice_amount": "Value",
    }
    row = dict(zip(headers, ["Acme", "INV-X", "2026-11-01", "2026-12-01", value]))
    preview = preview_records(headers, [row], mapping, date(2026, 12, 1))
    assert preview["error_rows"] == 1


def test_reject_payment_without_date_or_before_invoice() -> None:
    headers = ["Client", "Reference", "Issued", "Due", "Value", "Paid", "Paid On"]
    mapping = {
        "customer_name": "Client",
        "invoice_number": "Reference",
        "invoice_date": "Issued",
        "due_date": "Due",
        "invoice_amount": "Value",
        "paid_amount": "Paid",
        "payment_date": "Paid On",
    }
    rows = [
        dict(
            zip(headers, ["Acme", "INV-A", "2026-11-01", "2026-12-01", "50", "10", ""])
        ),
        dict(
            zip(
                headers,
                ["Acme", "INV-B", "2026-11-01", "2026-12-01", "50", "10", "2026-10-31"],
            )
        ),
    ]
    preview = preview_records(headers, rows, mapping, date(2026, 12, 1))
    assert preview["error_rows"] == 2


def test_reject_due_date_before_invoice_date() -> None:
    headers = ["Client", "Reference", "Issued", "Due", "Value"]
    mapping = {
        "customer_name": "Client",
        "invoice_number": "Reference",
        "invoice_date": "Issued",
        "due_date": "Due",
        "invoice_amount": "Value",
    }
    row = dict(zip(headers, ["Acme", "INV-X", "2026-11-02", "2026-11-01", "50"]))
    assert (
        preview_records(headers, [row], mapping, date(2026, 12, 1))["error_rows"] == 1
    )


def test_reject_oversized_upload() -> None:
    with pytest.raises(ImportFileError, match="10 MiB"):
        parse_upload("large.csv", b"a" * (10 * 1024 * 1024 + 1))


def test_different_customer_column_mapping_is_supported() -> None:
    headers = ["Debtor", "Document Ref", "Invoice day", "Settlement due", "Net total"]
    mapping = {
        "customer_name": "Debtor",
        "invoice_number": "Document Ref",
        "invoice_date": "Invoice day",
        "due_date": "Settlement due",
        "invoice_amount": "Net total",
    }
    row = dict(zip(headers, ["Acme", "INV-5", "2026-11-01", "2026-12-05", "125.00"]))
    preview = preview_records(headers, [row], mapping, date(2026, 12, 1))
    assert preview["valid_rows"] == 1
    assert preview["mapped_rows"][0]["customer_name"] == "Acme"


def test_suggest_mapping_from_common_company_headers() -> None:
    assert suggest_mapping(
        ["Client Name", "Invoice Ref", "Issue Date", "Due Date", "Net Total"]
    ) == {
        "customer_name": "Client Name",
        "invoice_number": "Invoice Ref",
        "invoice_date": "Issue Date",
        "due_date": "Due Date",
        "invoice_amount": "Net Total",
    }


def test_separate_payments_file_supports_multiple_partial_payments() -> None:
    invoice_headers = ["Client", "Ref", "Issued", "Due", "Value"]
    invoice_mapping = {
        "customer_name": "Client",
        "invoice_number": "Ref",
        "invoice_date": "Issued",
        "due_date": "Due",
        "invoice_amount": "Value",
    }
    invoice_row = dict(
        zip(invoice_headers, ["Acme", "INV-M", "2026-11-01", "2026-12-20", "10000"])
    )
    base = preview_records(
        invoice_headers, [invoice_row], invoice_mapping, date(2026, 12, 1)
    )
    payment_headers = ["Ref", "Received", "Paid"]
    payment_mapping = {
        "invoice_number": "Ref",
        "payment_date": "Received",
        "amount": "Paid",
    }
    payment_rows = [
        dict(zip(payment_headers, ["INV-M", "2026-11-15", "2500"])),
        dict(zip(payment_headers, ["INV-M", "2026-11-28", "1500"])),
    ]
    payment_preview = preview_payment_file(
        payment_headers, payment_rows, payment_mapping, base["mapped_rows"]
    )
    assert not payment_preview["errors"]
    preview = preview_records(
        invoice_headers,
        [invoice_row],
        invoice_mapping,
        date(2026, 12, 1),
        [
            {key: value for key, value in row.items() if key != "row"}
            for row in payment_preview["mapped_payments"]
        ],
    )
    assert preview["summary"]["payments"] == 2
    assert preview["summary"]["outstanding_balance"] == "6000"


def test_separate_payments_file_reports_invalid_references_and_amounts() -> None:
    result = preview_payment_file(
        ["Ref", "Date", "Amount"],
        [
            {"Ref": "UNKNOWN", "Date": "2026-11-20", "Amount": "5"},
            {"Ref": "INV-1", "Date": "2026-11-20", "Amount": "0"},
        ],
        {"invoice_number": "Ref", "payment_date": "Date", "amount": "Amount"},
        [
            {
                "invoice_number": "INV-1",
                "invoice_date": "2026-11-01",
                "customer_name": "Synthetic customer",
            }
        ],
    )
    assert [error["row"] for error in result["errors"]] == [2, 3]
