from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import CustomerSummaryResponse, CustomerUpdateRequest
from auth.dependencies import (
    AuthenticatedUser,
    get_accessible_customer,
    get_current_user,
    get_tenant_access,
    list_accessible_customers,
    require_roles,
)
from auth.permissions import Role
from db.models import AuditLog, Customer, User
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import resolve_user_names

router = APIRouter(prefix="/customers", tags=["customers"])

_EDITABLE_FIELDS = (
    "tier",
    "assigned_collector",
    "preferred_channel",
    "phone",
    "email",
    "contact_person",
    "sales_rep",
    "payment_terms",
    "credit_limit",
    "status",
)


def _customer_snapshot(customer: Customer) -> dict[str, object]:
    snapshot: dict[str, object] = {}
    for field_name in _EDITABLE_FIELDS:
        value = getattr(customer, field_name)
        if isinstance(value, UUID):
            snapshot[field_name] = str(value)
        elif isinstance(value, Decimal):
            snapshot[field_name] = format(value, "f")
        else:
            snapshot[field_name] = value
    return snapshot


def _serialize_customer(
    customer: Customer,
    collector_names: dict[UUID, str],
) -> CustomerSummaryResponse:
    collector_name = (
        collector_names.get(customer.assigned_collector)
        if customer.assigned_collector is not None
        else None
    )
    return CustomerSummaryResponse.model_validate(customer).model_copy(
        update={"assigned_collector_name": collector_name}
    )


@router.get("", response_model=list[CustomerSummaryResponse])
def list_customers(
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> list[CustomerSummaryResponse]:
    """List customers accessible to the current user (assigned-only for Collectors)."""
    customers = list_accessible_customers(access, current_user)
    collector_names = resolve_user_names(
        access,
        (customer.assigned_collector for customer in customers),
    )
    return [_serialize_customer(customer, collector_names) for customer in customers]


@router.get("/{customer_id}", response_model=CustomerSummaryResponse)
def get_customer(
    customer_id: UUID,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> CustomerSummaryResponse:
    """Fetch a single customer, enforcing tenant isolation and Collector assignment."""
    customer = get_accessible_customer(access, current_user, customer_id)
    collector_names = resolve_user_names(access, (customer.assigned_collector,))
    return _serialize_customer(customer, collector_names)


@router.patch("/{customer_id}", response_model=CustomerSummaryResponse)
def update_customer(
    customer_id: UUID,
    payload: CustomerUpdateRequest,
    current_user: AuthenticatedUser = Depends(
        require_roles(Role.OWNER, Role.FINANCE_MANAGER)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> CustomerSummaryResponse:
    """Update customer attributes within the authenticated tenant. Owner and Finance Manager only."""
    customer = access.get(Customer, customer_id)
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )

    if not payload.model_fields_set:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one field must be provided to update.",
        )

    if (
        "assigned_collector" in payload.model_fields_set
        and payload.assigned_collector is not None
    ):
        collector = access.get(User, payload.assigned_collector)
        if collector is None or collector.role != Role.COLLECTOR.value:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="assigned_collector must be an active Collector in the same tenant.",
            )

    updates = {
        field_name: getattr(payload, field_name)
        for field_name in payload.model_fields_set
    }
    before_snapshot = _customer_snapshot(customer)

    try:
        access.update(Customer, customer.id, updates)
        updated = access.get(Customer, customer.id)
        if updated is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Customer not found.",
            )
        access.insert(
            AuditLog,
            {
                "user_id": current_user.id,
                "action": "customer.update",
                "entity_type": "customer",
                "entity_id": str(updated.id),
                "before": before_snapshot,
                "after": _customer_snapshot(updated),
            },
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Customer could not be updated.",
        ) from exc

    collector_names = resolve_user_names(access, (updated.assigned_collector,))
    return _serialize_customer(updated, collector_names)
