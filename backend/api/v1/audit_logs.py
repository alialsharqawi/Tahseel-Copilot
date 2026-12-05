from __future__ import annotations

from fastapi import APIRouter, Depends

from api.v1.schemas import AuditLogResponse
from auth.dependencies import get_tenant_access, require_permission
from auth.permissions import Permission
from db.models import AuditLog
from db.tenant_access import TenantScopedDataAccess

router = APIRouter(prefix="/audit-logs", tags=["audit"])


@router.get("", response_model=list[AuditLogResponse])
def list_audit_logs(
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    _manager=Depends(require_permission(Permission.VIEW_AUDIT_LOG)),
) -> list[AuditLogResponse]:
    records = access.list(AuditLog, order_by=AuditLog.created_at.desc())
    return [AuditLogResponse.model_validate(record) for record in records]
