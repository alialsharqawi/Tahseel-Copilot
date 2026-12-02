from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from api.v1.schemas import (
    CustomerInvoiceListResponse,
    CustomerInvoiceResponse,
    CustomerPaymentResponse,
)
from auth.dependencies import (
    AuthenticatedUser,
    get_accessible_customer,
    get_current_user,
    get_tenant_access,
)
from core.receivables import (
    InvoiceInput,
    PaymentInput,
    ReceivablesValidationError,
    calculate_receivables,
)
from db.models import Invoice, Payment
from db.tenant_access import TenantScopedDataAccess

router = APIRouter(prefix="/customers", tags=["customer financials"])

_ZERO = Decimal("0")


def _utc_report_date() -> date:
    return datetime.now(timezone.utc).date()


def _load_customer_financials(
    access: TenantScopedDataAccess,
    customer_id: UUID,
) -> tuple[list[Invoice], list[Payment]]:
    invoices = access.list(
        Invoice,
        Invoice.customer_id == customer_id,
        order_by=Invoice.due_date,
    )
    payments = access.list(
        Payment,
        Payment.customer_id == customer_id,
        order_by=Payment.payment_date.desc(),
    )
    invoice_by_id = {invoice.id: invoice for invoice in invoices}

    for payment in payments:
        invoice = invoice_by_id.get(payment.invoice_id)
        if invoice is None or invoice.customer_id != payment.customer_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Customer financial data contains an invalid payment link.",
            )

    return invoices, payments


@router.get(
    "/{customer_id}/invoices",
    response_model=CustomerInvoiceListResponse,
    summary="Get customer invoices and receivables totals",
)
def list_customer_invoices(
    customer_id: UUID,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> CustomerInvoiceListResponse:
    get_accessible_customer(access, current_user, customer_id)
    invoices, payments = _load_customer_financials(access, customer_id)
    report_date = _utc_report_date()
    period_start = min([report_date, *(invoice.invoice_date for invoice in invoices)])

    invoice_inputs = [
        InvoiceInput(
            customer_id=str(invoice.customer_id),
            invoice_number=invoice.invoice_number,
            invoice_date=invoice.invoice_date,
            due_date=invoice.due_date,
            amount=invoice.amount,
            status=cast(Literal["open", "paid", "disputed"], invoice.status),
        )
        for invoice in invoices
    ]
    invoice_by_id = {invoice.id: invoice for invoice in invoices}
    payment_inputs = [
        PaymentInput(
            customer_id=str(payment.customer_id),
            invoice_number=invoice_by_id[payment.invoice_id].invoice_number,
            payment_date=payment.payment_date,
            amount=payment.amount,
        )
        for payment in payments
    ]

    try:
        receivables = calculate_receivables(
            invoices=invoice_inputs,
            payments=payment_inputs,
            report_date=report_date,
            period_start=period_start,
            period_end=report_date,
            opening_ar=None,
        )
    except ReceivablesValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Customer receivables data failed validation.",
        ) from exc

    results_by_number = {
        result.invoice_number: result for result in receivables.invoice_results
    }
    rows = []
    for invoice in invoices:
        result = results_by_number.get(invoice.invoice_number)
        paid_amount = (
            invoice.amount - result.balance + result.credit_balance
            if result is not None
            else _ZERO
        )
        balance = result.balance if result is not None else None
        days_overdue = (
            result.days_overdue
            if result is not None and result.balance > _ZERO
            else None
        )
        rows.append(
            CustomerInvoiceResponse(
                id=invoice.id,
                invoice_number=invoice.invoice_number,
                amount=invoice.amount,
                paid_amount=paid_amount,
                balance=balance,
                due_date=invoice.due_date,
                status=cast(Literal["open", "paid", "disputed"], invoice.status),
                days_overdue=days_overdue,
            )
        )

    return CustomerInvoiceListResponse(
        report_date=report_date,
        total_outstanding=receivables.total_outstanding,
        overdue_amount=receivables.overdue_amount,
        invoices=rows,
    )


@router.get(
    "/{customer_id}/payments",
    response_model=list[CustomerPaymentResponse],
    summary="Get customer payment history",
)
def list_customer_payments(
    customer_id: UUID,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> list[CustomerPaymentResponse]:
    get_accessible_customer(access, current_user, customer_id)
    invoices, payments = _load_customer_financials(access, customer_id)
    invoice_numbers = {invoice.id: invoice.invoice_number for invoice in invoices}
    return [
        CustomerPaymentResponse(
            id=payment.id,
            invoice_id=payment.invoice_id,
            invoice_number=invoice_numbers[payment.invoice_id],
            amount=payment.amount,
            payment_date=payment.payment_date,
            method=payment.method,
        )
        for payment in payments
    ]
