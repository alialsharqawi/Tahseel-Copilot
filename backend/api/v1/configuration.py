from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from auth.dependencies import (
    AuthenticatedUser,
    get_tenant_access,
    require_permission,
)
from auth.permissions import Permission
from configuration.schemas import (
    PolicyRuleCreate,
    PolicyRuleResponse,
    PolicyRuleUpdate,
    TenantSettingsResponse,
    TenantSettingsSchema,
)
from configuration.service import (
    ConfigurationRecordNotFound,
    TenantConfigurationService,
)
from db.models import PolicyRule, TenantSettings, User
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess

router = APIRouter(tags=["tenant configuration"])


def _to_settings_response(
    record: TenantSettings,
    access: TenantScopedDataAccess,
) -> TenantSettingsResponse:
    response = TenantSettingsResponse.model_validate(record)
    updated_by = record.updated_by
    if updated_by is None:
        return response
    user = access.get(User, updated_by)
    user_name = getattr(user, "name", None) if user is not None else None
    return response.model_copy(update={"updated_by_name": user_name})


def _to_policy_rule_response(
    record: PolicyRule,
    access: TenantScopedDataAccess,
    user_cache: dict[UUID, str | None] | None = None,
) -> PolicyRuleResponse:
    response = PolicyRuleResponse.model_validate(record)
    confirmed_by = record.confirmed_by
    if confirmed_by is None:
        return response
    if user_cache is not None and confirmed_by in user_cache:
        return response.model_copy(
            update={"confirmed_by_name": user_cache[confirmed_by]}
        )
    user = access.get(User, confirmed_by)
    user_name = getattr(user, "name", None) if user is not None else None
    if user_cache is not None:
        user_cache[confirmed_by] = user_name
    return response.model_copy(update={"confirmed_by_name": user_name})


@router.get(
    "/settings",
    response_model=TenantSettingsResponse,
    summary="Get tenant settings",
)
def get_settings(
    user: AuthenticatedUser = Depends(
        require_permission(Permission.EDIT_TENANT_SETTINGS)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> TenantSettingsResponse:
    try:
        record = TenantConfigurationService(access).get_settings(user.tenant_id)
    except ConfigurationRecordNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _to_settings_response(record, access)


@router.put(
    "/settings",
    response_model=TenantSettingsResponse,
    summary="Create or update tenant settings",
)
def put_settings(
    payload: TenantSettingsSchema,
    user: AuthenticatedUser = Depends(
        require_permission(Permission.EDIT_TENANT_SETTINGS)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> TenantSettingsResponse:
    try:
        record = TenantConfigurationService(access).put_settings(
            user.tenant_id,
            user.id,
            payload,
        )
        db.commit()
        db.refresh(record)
    except ConfigurationRecordNotFound as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Tenant settings could not be saved.",
        ) from exc
    return _to_settings_response(record, access)


@router.get(
    "/policy-rules",
    response_model=list[PolicyRuleResponse],
    summary="List tenant policy rules",
)
def list_policy_rules(
    _user: AuthenticatedUser = Depends(
        require_permission(Permission.MANAGE_POLICY_RULES)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> list[PolicyRuleResponse]:
    records = TenantConfigurationService(access).list_policy_rules()
    user_cache: dict[UUID, str | None] = {}
    return [_to_policy_rule_response(record, access, user_cache) for record in records]


@router.post(
    "/policy-rules",
    response_model=PolicyRuleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a tenant policy rule",
)
def create_policy_rule(
    payload: PolicyRuleCreate,
    user: AuthenticatedUser = Depends(
        require_permission(Permission.MANAGE_POLICY_RULES)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> PolicyRuleResponse:
    try:
        record = TenantConfigurationService(access).create_policy_rule(
            user.id,
            payload,
        )
        db.commit()
        db.refresh(record)
    except ConfigurationRecordNotFound as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Policy rule could not be created.",
        ) from exc
    return _to_policy_rule_response(record, access)


@router.patch(
    "/policy-rules/{rule_id}",
    response_model=PolicyRuleResponse,
    summary="Update a tenant policy rule",
)
def update_policy_rule(
    rule_id: UUID,
    payload: PolicyRuleUpdate,
    user: AuthenticatedUser = Depends(
        require_permission(Permission.MANAGE_POLICY_RULES)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> PolicyRuleResponse:
    try:
        record = TenantConfigurationService(access).update_policy_rule(
            user.id,
            rule_id,
            payload,
        )
        db.commit()
        db.refresh(record)
    except ConfigurationRecordNotFound as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Policy rule could not be updated.",
        ) from exc
    return _to_policy_rule_response(record, access)


@router.post(
    "/policy-rules/{rule_id}/confirm",
    response_model=PolicyRuleResponse,
    summary="Confirm a tenant policy rule",
)
def confirm_policy_rule(
    rule_id: UUID,
    user: AuthenticatedUser = Depends(
        require_permission(Permission.MANAGE_POLICY_RULES)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> PolicyRuleResponse:
    try:
        record = TenantConfigurationService(access).confirm_policy_rule(
            user.id, rule_id
        )
        db.commit()
        db.refresh(record)
    except ConfigurationRecordNotFound as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail="Policy rule could not be confirmed.",
        ) from exc
    return _to_policy_rule_response(record, access)
