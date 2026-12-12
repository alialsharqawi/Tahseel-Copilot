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


def test_amounts_strip_currency_tokens_commas_and_reject_numeric_overflow() -> None:
    headers = ["Client", "Ref", "Issued", "Due", "Amount"]
    mapping = {
        "customer_name": "Client",
        "invoice_number": "Ref",
        "invoice_date": "Issued",
        "due_date": "Due",
        "invoice_amount": "Amount",
    }
    rows = [
        dict(zip(headers, ["A", "INV-1", "2026-01-01", "2026-02-01", "EGP 32,500"])),
        dict(
            zip(headers, ["B", "INV-2", "2026-01-01", "2026-02-01", "25,000.50 L.E."])
        ),
        dict(zip(headers, ["C", "INV-3", "2026-01-01", "2026-02-01", "ج.م. 1,250.25"])),
        dict(zip(headers, ["D", "INV-4", "2026-01-01", "2026-02-01", "500 جنيه"])),
        dict(zip(headers, ["E", "INV-5", "2026-01-01", "2026-02-01", "جنية 750.00"])),
        dict(zip(headers, ["F", "INV-6", "2026-01-01", "2026-02-01", "1000000000000"])),
    ]
    preview = preview_records(headers, rows, mapping, date(2026, 3, 1))
    assert preview["valid_rows"] == 5
    assert preview["error_rows"] == 1
    assert [row["invoice_amount"] for row in preview["mapped_rows"][:5]] == [
        "32500",
        "25000.50",
        "1250.25",
        "500",
        "750.00",
    ]
    assert any(
        error["row"] == 7 and "NUMERIC(14,2)" in error["reason"]
        for error in preview["errors"]
    )


def test_cumulative_inline_and_external_payments_overflow_is_rejected_in_preview() -> (
    None
):
    headers = ["Client", "Ref", "Issued", "Due", "Amount", "Paid", "Paid On"]
    mapping = {
        "customer_name": "Client",
        "invoice_number": "Ref",
        "invoice_date": "Issued",
        "due_date": "Due",
        "invoice_amount": "Amount",
        "paid_amount": "Paid",
        "payment_date": "Paid On",
    }
    rows = [
        dict(
            zip(
                headers,
                [
                    "Acme",
                    "INV-OVERFLOW",
                    "2026-01-01",
                    "2026-02-01",
                    "1000",
                    "600000000000",
                    "2026-01-10",
                ],
            )
        )
    ]
    base = preview_records(headers, rows, mapping, date(2026, 3, 1))
    payment_preview = preview_payment_file(
        ["Ref", "Date", "Amount"],
        [{"Ref": "INV-OVERFLOW", "Date": "2026-01-15", "Amount": "500000000000"}],
        {"invoice_number": "Ref", "payment_date": "Date", "amount": "Amount"},
        base["mapped_rows"],
    )
    assert any("NUMERIC(14,2)" in err["reason"] for err in payment_preview["errors"])

    direct = preview_records(
        headers,
        rows,
        mapping,
        date(2026, 3, 1),
        external_payments=[
            {
                "invoice_number": "INV-OVERFLOW",
                "payment_date": "2026-01-15",
                "amount": "500000000000",
            }
        ],
    )
    assert direct["error_rows"] == 1
    assert direct["summary"]["invoices"] == 0
    assert any("NUMERIC(14,2)" in err["reason"] for err in direct["errors"])


def test_flexible_dates_and_demo_sample_csv_parse_cleanly() -> None:
    from pathlib import Path

    sample_path = (
        Path(__file__).resolve().parents[2]
        / "data"
        / "demo"
        / "receivables_import_sample.csv"
    )
    headers, rows = parse_upload(sample_path.name, sample_path.read_bytes())
    mapping = suggest_mapping(headers)
    assert mapping["phone"] == "phone"
    assert mapping["email"] == "email"
    assert mapping["status"] == "status"

    preview = preview_records(headers, rows, mapping, date(2026, 8, 1))
    assert preview["row_count"] == 7
    assert preview["valid_rows"] == 6
    assert preview["error_rows"] == 1
    assert len(preview["errors"]) == 1
    assert preview["errors"][0]["row"] == 5
    assert "Duplicate invoice number: SYN-IMP-003" in preview["errors"][0]["reason"]
    by_number = {
        row["invoice_number"]: row for row in preview["mapped_rows"] if row["row"] != 5
    }
    assert by_number["SYN-IMP-002"]["invoice_date"] == "2026-02-15"
    assert by_number["SYN-IMP-002"]["invoice_amount"] == "25000.50"
    assert by_number["SYN-IMP-002"]["status"] == "paid"
    assert by_number["SYN-IMP-004"]["invoice_date"] == "2026-04-15"
    assert by_number["SYN-IMP-004"]["invoice_amount"] == "32500"
    assert by_number["SYN-IMP-004"]["status"] == "disputed"
    assert by_number["SYN-IMP-006"]["invoice_date"] == "2026-06-20"
    assert by_number["SYN-IMP-006"]["invoice_amount"] == "1500.75"


def test_invalid_status_enum_is_rejected() -> None:
    headers = ["Client", "Ref", "Issued", "Due Date", "Amount", "Status"]
    mapping = suggest_mapping(headers)
    rows = [
        dict(
            zip(
                headers,
                ["Acme", "INV-1", "2026-01-01", "2026-02-01", "100", "cancelled"],
            )
        )
    ]
    preview = preview_records(headers, rows, mapping, date(2026, 3, 1))
    assert preview["error_rows"] == 1
    assert preview["summary"]["invoices"] == 0
    assert any("open, paid, disputed" in err["reason"] for err in preview["errors"])


def test_large_6000_row_preview_token_stays_compact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from services.data_import import decode_preview, encode_preview

    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    payload = {
        "tenant_id": "11111111-1111-1111-1111-111111111111",
        "user_id": "22222222-2222-2222-2222-222222222222",
        "rows": [
            {
                "Client": f"Customer {idx}",
                "Ref": f"INV-{idx:05d}",
                "Issued": "2026-01-01",
                "Due": "2026-02-01",
                "Amount": "1500.00",
            }
            for idx in range(6000)
        ],
    }
    token = encode_preview(payload)
    assert len(token.encode("utf-8")) < 512
    decoded = decode_preview(token)
    assert len(decoded["rows"]) == 6000
    assert decoded["rows"][5999]["Ref"] == "INV-05999"


def test_csv_parser_handles_null_bytes_oversized_fields_bom_fallback_and_blank_line_numbers() -> (
    None
):
    with pytest.raises(ImportFileError, match="null bytes"):
        parse_upload("utf16.csv", "Client,Ref\nA,1\n".encode("utf-16"))

    oversized_cell = "x" * 200_000
    with pytest.raises(ImportFileError, match="malformed|oversized"):
        parse_upload("huge_cell.csv", f"Client,Ref\n{oversized_cell},1\n".encode())

    # UTF-8 BOM followed by cp1256 Arabic bytes: BOM must be stripped before cp1256 fallback.
    cp1256_bytes = b"\xef\xbb\xbfClient,Ref\n" + "شركة".encode("cp1256") + b",INV-1\n"
    headers, rows = parse_upload("mixed_bom.csv", cp1256_bytes)
    assert headers == ["Client", "Ref"]
    assert rows[0]["Client"] == "شركة"

    # Blank line at physical line 3 must preserve line 4 on the invalid row.
    csv_with_blank = (
        b"Client,Ref,Issued,Due Date,Amount\n"
        b"Acme,INV-1,2026-01-01,2026-02-01,100\n"
        b"\n"
        b"Beta,INV-2,bad-date,2026-02-01,100\n"
    )
    headers, rows = parse_upload("blanks.csv", csv_with_blank)
    preview = preview_records(headers, rows, suggest_mapping(headers), date(2026, 3, 1))
    assert preview["errors"][0]["row"] == 4


def test_xlsx_parser_strips_trailing_empty_columns_skips_blank_rows_and_cleans_floats() -> (
    None
):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Client", "Ref", "Issued", "Due", "Amount", None, None])
    sheet.append(["Acme", "INV-1", "2026-01-01", "2026-02-01", 0.1 + 0.2, None, None])
    sheet.append([None, None, None, None, None, None, None])
    sheet.append(["Beta", "INV-2", "2026-01-01", "2026-02-01", 1500.0, None, None])
    stream = BytesIO()
    workbook.save(stream)

    headers, rows = parse_upload("clean.xlsx", stream.getvalue())
    assert headers == ["Client", "Ref", "Issued", "Due", "Amount"]
    assert len(rows) == 2
    assert rows[0]["Amount"] == "0.3"
    assert rows[1]["Amount"] == "1500"
    assert getattr(rows[0], "source_row") == 2
    assert getattr(rows[1], "source_row") == 4


def test_preview_summary_excludes_failed_inline_payment_and_existing_db_invoices() -> (
    None
):
    headers = ["Client", "Ref", "Issued", "Due", "Amount", "Paid", "Paid On"]
    mapping = {
        "customer_name": "Client",
        "invoice_number": "Ref",
        "invoice_date": "Issued",
        "due_date": "Due",
        "invoice_amount": "Amount",
        "paid_amount": "Paid",
        "payment_date": "Paid On",
    }
    rows = [
        dict(
            zip(
                headers,
                ["Good Co", "INV-GOOD", "2026-01-01", "2026-02-01", "1000", "", ""],
            )
        ),
        dict(
            zip(
                headers,
                [
                    "Bad Pay Co",
                    "INV-BADPAY",
                    "2026-01-01",
                    "2026-02-01",
                    "5000",
                    "100",
                    "",
                ],
            )
        ),
        dict(
            zip(
                headers,
                ["Dup Co", "INV-EXISTING", "2026-01-01", "2026-02-01", "9000", "", ""],
            )
        ),
    ]
    preview = preview_records(
        headers,
        rows,
        mapping,
        date(2026, 3, 1),
        existing_invoice_numbers={"INV-EXISTING"},
    )
    assert preview["valid_rows"] == 1
    assert preview["error_rows"] == 2
    assert preview["summary"] == {
        "customers": 1,
        "invoices": 1,
        "payments": 0,
        "outstanding_balance": "1000",
    }


def test_suggest_mapping_supports_arabic_headers_across_all_fields():
    headers = [
        "اسم العميل",
        "رقم الفاتورة",
        "تاريخ الفاتورة",
        "تاريخ الاستحقاق",
        "قيمة الفاتورة",
        "المبلغ المسدد",
        "تاريخ السداد",
        "مندوب المبيعات",
        "شروط السداد",
        "الهاتف",
        "البريد الإلكتروني",
        "الحالة",
    ]
    assert suggest_mapping(headers) == {
        "customer_name": "اسم العميل",
        "invoice_number": "رقم الفاتورة",
        "invoice_date": "تاريخ الفاتورة",
        "due_date": "تاريخ الاستحقاق",
        "invoice_amount": "قيمة الفاتورة",
        "paid_amount": "المبلغ المسدد",
        "payment_date": "تاريخ السداد",
        "sales_rep": "مندوب المبيعات",
        "payment_terms": "شروط السداد",
        "phone": "الهاتف",
        "email": "البريد الإلكتروني",
        "status": "الحالة",
    }
