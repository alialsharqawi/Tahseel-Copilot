from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from api.v1.schemas import AuditLogResponse
from auth.dependencies import get_tenant_access, require_permission
from auth.permissions import Permission
from db.models import AuditLog
from db.tenant_access import TenantScopedDataAccess
from services.financial_loader import resolve_user_names

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=list[AuditLogResponse])
def list_audit_logs(
    action: str | None = Query(default=None, max_length=120),
    entity_type: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=500),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    _manager=Depends(require_permission(Permission.VIEW_AUDIT_LOG)),
) -> list[AuditLogResponse]:
    conditions = []
    if action is not None:
        normalized_action = action.strip()
        if normalized_action:
            conditions.append(AuditLog.action == normalized_action)
    if entity_type is not None:
        normalized_entity_type = entity_type.strip()
        if normalized_entity_type:
            conditions.append(AuditLog.entity_type == normalized_entity_type)

    records = access.list(
        AuditLog,
        *conditions,
        limit=limit,
        order_by=AuditLog.created_at.desc(),
    )
    user_names = resolve_user_names(access, (record.user_id for record in records))
    return [
        AuditLogResponse.model_validate(record).model_copy(
            update={"user_name": user_names.get(record.user_id)}
        )
        for record in records
    ]
