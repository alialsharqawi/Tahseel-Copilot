from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import (
    CustomerInvoiceListResponse,
    CustomerInvoiceResponse,
    CustomerPaymentResponse,
    DisputedInvoiceItemResponse,
    DisputedInvoiceListResponse,
    InvoiceDisputeRequest,
)
from auth.dependencies import (
    AuthenticatedUser,
    get_accessible_customer,
    get_current_user,
    get_tenant_access,
    list_accessible_customers,
)
from auth.permissions import Permission, has_permission
from core.receivables import (
    ReceivablesValidationError,
    calculate_receivables,
)
from db.models import AuditLog, Invoice
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import (
    FinancialDataIntegrityError,
    load_financial_data,
    load_tenant_settings,
    resolve_user_names,
    tenant_today,
    utc_today,
)

router = APIRouter(prefix="/customers", tags=["customer financials"])
invoices_router = APIRouter(prefix="/invoices", tags=["customer financials"])

_ZERO = Decimal("0")


def _utc_report_date() -> date:
    return utc_today()


def _default_report_date(access: TenantScopedDataAccess) -> date:
    settings = load_tenant_settings(access, fallback_default=True)
    if settings.timezone == "UTC":
        return _utc_report_date()
    return tenant_today(settings)


@router.get(
    "/{customer_id}/invoices",
    response_model=CustomerInvoiceListResponse,
    summary="Get customer invoices and receivables totals",
)
def list_customer_invoices(
    customer_id: UUID,
    report_date: date | None = None,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> CustomerInvoiceListResponse:
    get_accessible_customer(access, current_user, customer_id)
    resolved_report_date = (
        _default_report_date(access) if report_date is None else report_date
    )
    try:
        financial_data = load_financial_data(
            access,
            resolved_report_date,
            customer_ids=[customer_id],
            include_promises=False,
        )
    except FinancialDataIntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Customer financial data contains an invalid payment link.",
        ) from exc

    eligible_invoices = sorted(
        financial_data.eligible_invoices,
        key=lambda invoice: invoice.due_date,
    )
    period_start = min(
        [resolved_report_date, *(invoice.invoice_date for invoice in eligible_invoices)]
    )

    try:
        receivables = calculate_receivables(
            invoices=financial_data.invoice_inputs,
            payments=financial_data.payment_inputs,
            report_date=resolved_report_date,
            period_start=period_start,
            period_end=resolved_report_date,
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
    for invoice in eligible_invoices:
        result = results_by_number.get(invoice.invoice_number)
        paid_amount = (
            invoice.amount - result.balance + result.credit_balance
            if result is not None
            else _ZERO
        )
        balance = result.balance if result is not None else None
        credit_balance = result.credit_balance if result is not None else _ZERO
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
                credit_balance=credit_balance,
                due_date=invoice.due_date,
                status=cast(Literal["open", "paid", "disputed"], invoice.status),
                days_overdue=days_overdue,
                dispute_reason=getattr(invoice, "dispute_reason", None),
            )
        )

    disputed_invoice_count = sum(
        1
        for result in receivables.invoice_results
        if result.disputed and result.balance > _ZERO
    )
    total_credit_balance = sum(
        (result.credit_balance for result in receivables.invoice_results),
        _ZERO,
    )

    return CustomerInvoiceListResponse(
        report_date=resolved_report_date,
        total_outstanding=receivables.total_outstanding,
        overdue_amount=receivables.overdue_amount,
        disputed_outstanding=receivables.disputed_outstanding,
        disputed_invoice_count=disputed_invoice_count,
        total_credit_balance=total_credit_balance,
        invoices=rows,
    )


@router.get(
    "/{customer_id}/payments",
    response_model=list[CustomerPaymentResponse],
    summary="Get customer payment history",
)
def list_customer_payments(
    customer_id: UUID,
    report_date: date | None = None,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> list[CustomerPaymentResponse]:
    get_accessible_customer(access, current_user, customer_id)
    resolved_report_date = (
        _default_report_date(access) if report_date is None else report_date
    )
    try:
        financial_data = load_financial_data(
            access,
            resolved_report_date,
            customer_ids=[customer_id],
            include_promises=False,
        )
    except FinancialDataIntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Customer financial data contains an invalid payment link.",
        ) from exc

    ordered_payments = sorted(
        financial_data.eligible_payments,
        key=lambda payment: payment.payment_date,
        reverse=True,
    )
    return [
        CustomerPaymentResponse(
            id=payment.id,
            invoice_id=payment.invoice_id,
            invoice_number=financial_data.invoice_by_id[
                payment.invoice_id
            ].invoice_number,
            amount=payment.amount,
            payment_date=payment.payment_date,
            method=payment.method,
        )
        for payment in ordered_payments
    ]


def _invoice_dispute_snapshot(invoice: Invoice) -> dict[str, object]:
    disputed_by = getattr(invoice, "disputed_by", None)
    disputed_at = getattr(invoice, "disputed_at", None)
    return {
        "status": invoice.status,
        "dispute_reason": getattr(invoice, "dispute_reason", None),
        "disputed_by": str(disputed_by) if disputed_by is not None else None,
        "disputed_at": disputed_at.isoformat() if disputed_at is not None else None,
    }


@router.patch(
    "/{customer_id}/invoices/{invoice_id}/dispute",
    response_model=CustomerInvoiceResponse,
    summary="Mark an invoice as disputed or clear an existing dispute",
)
def toggle_invoice_dispute(
    customer_id: UUID,
    invoice_id: UUID,
    payload: InvoiceDisputeRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> CustomerInvoiceResponse:
    customer = get_accessible_customer(access, current_user, customer_id)
    invoice = access.get(Invoice, invoice_id)
    if invoice is None or invoice.customer_id != customer.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Invoice not found for this customer.",
        )

    resolved_report_date = _utc_report_date()
    try:
        financial_data = load_financial_data(
            access,
            resolved_report_date,
            customer_ids=[customer_id],
            include_promises=False,
        )
    except FinancialDataIntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Customer financial data contains an invalid payment link.",
        ) from exc

    period_start = min(
        [
            resolved_report_date,
            *(item.invoice_date for item in financial_data.eligible_invoices),
        ]
    )
    try:
        receivables = calculate_receivables(
            invoices=financial_data.invoice_inputs,
            payments=financial_data.payment_inputs,
            report_date=resolved_report_date,
            period_start=period_start,
            period_end=resolved_report_date,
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
    invoice_result = results_by_number.get(invoice.invoice_number)
    before_snapshot = _invoice_dispute_snapshot(invoice)

    if payload.disputed:
        if not has_permission(current_user.role, Permission.DISPUTE_INVOICE):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions to dispute an invoice.",
            )
        reason = payload.reason.strip() if payload.reason else ""
        if not reason:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A non-empty dispute reason is required.",
            )
        if invoice.status == "paid" or (
            invoice_result is not None and invoice_result.balance <= _ZERO
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Fully paid invoices cannot be marked as disputed.",
            )
        disputed_at = datetime.now(timezone.utc)
        updates: dict[str, object] = {
            "status": "disputed",
            "dispute_reason": reason,
            "disputed_by": current_user.id,
            "disputed_at": disputed_at,
        }
        audit_action = "invoice.dispute"
        audit_after: dict[str, object] = {
            "status": "disputed",
            "dispute_reason": reason,
            "disputed_by": str(current_user.id),
            "disputed_at": disputed_at.isoformat(),
            "manager_alert": True,
        }
    else:
        if not has_permission(current_user.role, Permission.CLEAR_DISPUTE):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only Owner or Finance Manager can clear an invoice dispute.",
            )
        if invoice.status != "disputed":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Invoice is not currently disputed.",
            )
        updates = {
            "status": "open",
            "dispute_reason": None,
            "disputed_by": None,
            "disputed_at": None,
        }
        audit_action = "invoice.dispute_clear"
        audit_after = {
            "status": "open",
            "clear_reason": payload.reason,
        }

    try:
        access.update(Invoice, invoice.id, updates)
        updated = access.get(Invoice, invoice.id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Invoice not found for this customer.",
            )
        access.insert(
            AuditLog,
            {
                "user_id": current_user.id,
                "action": audit_action,
                "entity_type": "invoice",
                "entity_id": str(updated.id),
                "before": before_snapshot,
                "after": audit_after,
            },
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Invoice dispute status could not be updated.",
        ) from exc

    paid_amount = (
        updated.amount - invoice_result.balance + invoice_result.credit_balance
        if invoice_result is not None
        else _ZERO
    )
    balance = invoice_result.balance if invoice_result is not None else None
    days_overdue = (
        invoice_result.days_overdue
        if invoice_result is not None and invoice_result.balance > _ZERO
        else None
    )
    return CustomerInvoiceResponse(
        id=updated.id,
        invoice_number=updated.invoice_number,
        amount=updated.amount,
        paid_amount=paid_amount,
        balance=balance,
        due_date=updated.due_date,
        status=cast(Literal["open", "paid", "disputed"], updated.status),
        days_overdue=days_overdue,
        dispute_reason=getattr(updated, "dispute_reason", None),
    )


@invoices_router.get(
    "/disputed",
    response_model=DisputedInvoiceListResponse,
    summary="List disputed invoices scoped to tenant and role",
)
def list_disputed_invoices(
    report_date: date | None = None,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> DisputedInvoiceListResponse:
    resolved_report_date = (
        _default_report_date(access) if report_date is None else report_date
    )
    accessible_customers = list_accessible_customers(access, current_user)
    customers_by_id = {customer.id: customer for customer in accessible_customers}
    if not customers_by_id:
        return DisputedInvoiceListResponse(
            report_date=resolved_report_date,
            count=0,
            total_disputed_outstanding=_ZERO,
            items=[],
        )

    try:
        financial_data = load_financial_data(
            access,
            resolved_report_date,
            customer_ids=list(customers_by_id.keys()),
            include_promises=False,
        )
    except FinancialDataIntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Customer financial data contains an invalid payment link.",
        ) from exc

    disputed_invoices = [
        invoice
        for invoice in financial_data.eligible_invoices
        if invoice.status == "disputed" and invoice.customer_id in customers_by_id
    ]
    if not disputed_invoices:
        return DisputedInvoiceListResponse(
            report_date=resolved_report_date,
            count=0,
            total_disputed_outstanding=_ZERO,
            items=[],
        )

    period_start = min(
        [
            resolved_report_date,
            *(invoice.invoice_date for invoice in financial_data.eligible_invoices),
        ]
    )
    try:
        receivables = calculate_receivables(
            invoices=financial_data.invoice_inputs,
            payments=financial_data.payment_inputs,
            report_date=resolved_report_date,
            period_start=period_start,
            period_end=resolved_report_date,
            opening_ar=None,
        )
    except ReceivablesValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Disputed receivables data failed validation.",
        ) from exc

    results_by_key = {
        (result.customer_id, result.invoice_number): result
        for result in receivables.invoice_results
    }
    user_ids: list[UUID | None] = []
    for invoice in disputed_invoices:
        user_ids.append(getattr(invoice, "disputed_by", None))
        customer = customers_by_id[invoice.customer_id]
        user_ids.append(getattr(customer, "assigned_collector", None))
    user_names = resolve_user_names(access, user_ids)

    disputed_invoices.sort(
        key=lambda inv: (
            inv.due_date,
            inv.invoice_number,
        )
    )
    items: list[DisputedInvoiceItemResponse] = []
    total_disputed_outstanding = _ZERO
    for invoice in disputed_invoices:
        customer = customers_by_id[invoice.customer_id]
        result = results_by_key.get((str(invoice.customer_id), invoice.invoice_number))
        balance = result.balance if result is not None else _ZERO
        paid_amount = (
            invoice.amount - result.balance + result.credit_balance
            if result is not None
            else _ZERO
        )
        days_overdue = (
            result.days_overdue
            if result is not None and result.balance > _ZERO
            else None
        )
        total_disputed_outstanding += balance
        disputed_by = getattr(invoice, "disputed_by", None)
        assigned_collector = getattr(customer, "assigned_collector", None)
        items.append(
            DisputedInvoiceItemResponse(
                id=invoice.id,
                customer_id=invoice.customer_id,
                customer_name=customer.name,
                invoice_number=invoice.invoice_number,
                invoice_date=invoice.invoice_date,
                due_date=invoice.due_date,
                amount=invoice.amount,
                paid_amount=paid_amount,
                balance=balance,
                days_overdue=days_overdue,
                status="disputed",
                dispute_reason=getattr(invoice, "dispute_reason", None),
                disputed_by=disputed_by,
                disputed_by_name=(
                    user_names.get(disputed_by) if disputed_by is not None else None
                ),
                disputed_at=getattr(invoice, "disputed_at", None),
                assigned_collector=assigned_collector,
                assigned_collector_name=(
                    user_names.get(assigned_collector)
                    if assigned_collector is not None
                    else None
                ),
            )
        )

    return DisputedInvoiceListResponse(
        report_date=resolved_report_date,
        count=len(items),
        total_disputed_outstanding=total_disputed_outstanding,
        items=items,
    )
