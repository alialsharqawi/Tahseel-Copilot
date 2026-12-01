from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status

from api.v1.schemas import ErrorResponse, ForecastResponse
from auth.dependencies import get_tenant_access, require_permission
from auth.permissions import Permission
from core.forecast import ForecastValidationError, PromiseInput, calculate_forecast
from core.receivables import (
    InvoiceInput,
    PaymentInput,
    ReceivablesValidationError,
)
from db.models import Invoice, Payment, PromiseToPay
from db.tenant_access import TenantScopedDataAccess

router = APIRouter(prefix="/forecast", tags=["forecast"])


@router.get(
    "",
    response_model=ForecastResponse,
    summary="Get an expected-cash forecast",
    description=(
        "Return a tenant-scoped 7-day or 30-day estimate with an indicative range "
        "and confidence. The forecast is not guaranteed cash."
    ),
    dependencies=[Depends(require_permission(Permission.VIEW_EXECUTIVE_DASHBOARD))],
    responses={
        401: {
            "model": ErrorResponse,
            "description": "Bearer token is missing, invalid, expired, or inactive.",
        },
        403: {
            "model": ErrorResponse,
            "description": "The authenticated user cannot view forecast data.",
        },
        422: {
            "model": ErrorResponse,
            "description": "The window or as-of date is invalid.",
        },
        500: {
            "model": ErrorResponse,
            "description": "Stored forecast data failed validation.",
        },
    },
)
def get_forecast(
    window: Literal["7", "30"],
    as_of: date | None = None,
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> ForecastResponse:
    if window not in ("7", "30"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="window must be 7 or 30.",
        )
    window_days = int(window)
    resolved_as_of = date.today() if as_of is None else as_of

    invoices = access.list(Invoice)
    payments = access.list(Payment)
    promises = access.list(PromiseToPay)

    invoice_by_id = {invoice.id: invoice for invoice in invoices}
    invoice_inputs: list[InvoiceInput] = []
    for invoice in invoices:
        invoice_inputs.append(
            InvoiceInput(
                customer_id=str(invoice.customer_id),
                invoice_number=invoice.invoice_number,
                invoice_date=invoice.invoice_date,
                due_date=invoice.due_date,
                amount=invoice.amount,
                status=invoice.status,
            )
        )

    payment_inputs: list[PaymentInput] = []
    for payment in payments:
        if payment.payment_date > resolved_as_of:
            continue
        invoice = invoice_by_id.get(payment.invoice_id)
        if invoice is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Forecast data contains a payment whose invoice is unavailable "
                    "in the authenticated tenant."
                ),
            )
        if payment.customer_id != invoice.customer_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Forecast data contains a payment whose customer does not "
                    "match its invoice."
                ),
            )
        payment_inputs.append(
            PaymentInput(
                customer_id=str(payment.customer_id),
                invoice_number=invoice.invoice_number,
                payment_date=payment.payment_date,
                amount=payment.amount,
            )
        )

    promise_inputs: list[PromiseInput] = []
    for promise in promises:
        # A historical forecast may only use promises that had been recorded
        # by its cutoff, even when the promise date or current status is older.
        if promise.created_at.date() > resolved_as_of:
            continue
        invoice = invoice_by_id.get(promise.invoice_id)
        if invoice is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Forecast data contains a promise whose invoice is unavailable "
                    "in the authenticated tenant."
                ),
            )
        if promise.customer_id != invoice.customer_id:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=(
                    "Forecast data contains a promise whose customer does not "
                    "match its invoice."
                ),
            )
        resolved_at = (
            promise.resolved_at.date() if promise.resolved_at is not None else None
        )
        promise_inputs.append(
            PromiseInput(
                customer_id=str(promise.customer_id),
                invoice_number=invoice.invoice_number,
                promised_amount=promise.promised_amount,
                promise_date=promise.promise_date,
                status=promise.status,
                resolved_at=resolved_at,
            )
        )

    try:
        result = calculate_forecast(
            invoices=invoice_inputs,
            payments=payment_inputs,
            promises=promise_inputs,
            as_of=resolved_as_of,
            window_days=window_days,
        )
    except (ForecastValidationError, ReceivablesValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Forecast data failed validation.",
        ) from exc
    return ForecastResponse(
        as_of=result.as_of,
        window_days=window_days,
        window_start=result.window_start,
        window_end=result.window_end,
        availability=result.availability,
        low=result.low,
        expected=result.expected,
        high=result.high,
        confidence=result.confidence,
        excluded_disputed_amount=result.excluded_disputed_amount,
        unavailable_reason=result.unavailable_reason,
    )
