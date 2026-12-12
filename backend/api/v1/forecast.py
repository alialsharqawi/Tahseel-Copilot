from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status

from api.v1.schemas import ErrorResponse, ForecastResponse
from auth.dependencies import get_tenant_access, require_permission
from auth.permissions import Permission
from core.forecast import (
    ForecastDateRangeError,
    ForecastValidationError,
    calculate_forecast,
)
from core.receivables import ReceivablesValidationError
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import (
    FinancialDataIntegrityError,
    load_financial_data,
    load_tenant_settings,
    tenant_today,
    utc_today,
)

router = APIRouter(prefix="/forecast", tags=["forecast"])

_INTEGRITY_DETAILS = {
    "payment_missing_invoice": (
        "Forecast data contains a payment whose invoice is unavailable "
        "in the authenticated tenant."
    ),
    "payment_customer_mismatch": (
        "Forecast data contains a payment whose customer does not match its invoice."
    ),
    "promise_missing_invoice": (
        "Forecast data contains a promise whose invoice is unavailable "
        "in the authenticated tenant."
    ),
    "promise_customer_mismatch": (
        "Forecast data contains a promise whose customer does not match its invoice."
    ),
}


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
    if as_of is None:
        settings = load_tenant_settings(access, fallback_default=True)
        resolved_as_of = (
            utc_today() if settings.timezone == "UTC" else tenant_today(settings)
        )
    else:
        resolved_as_of = as_of

    try:
        financial_data = load_financial_data(access, resolved_as_of)
    except FinancialDataIntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=_INTEGRITY_DETAILS[exc.reason],
        ) from exc

    try:
        result = calculate_forecast(
            invoices=financial_data.invoice_inputs,
            payments=financial_data.payment_inputs,
            promises=financial_data.forecast_promise_inputs,
            as_of=resolved_as_of,
            window_days=window_days,
        )
    except ForecastDateRangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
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
