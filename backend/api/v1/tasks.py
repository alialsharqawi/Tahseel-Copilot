from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import (
    CollectionTaskResponse,
    TaskCreateRequest,
    TaskUpdateRequest,
)
from auth.dependencies import (
    AuthenticatedUser,
    get_current_user,
    get_tenant_access,
    require_permission,
)
from auth.permissions import Permission
from db.models import CollectionTask, Customer, User
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.recommendations import RecommendationUnavailableError
from services.tasks import (
    TaskConflictError,
    TaskForbiddenError,
    TaskService,
    TaskUnavailableError,
    TaskValidationError,
)

router = APIRouter(prefix="/tasks", tags=["tasks"])


def _enrich_responses(
    records: list[CollectionTask],
    access: TenantScopedDataAccess,
) -> list[CollectionTaskResponse]:
    if not records:
        return []
    customer_ids = list({record.customer_id for record in records})
    assignee_ids = list({record.assigned_to for record in records})
    customers = access.list(Customer, Customer.id.in_(customer_ids))
    users = access.list(User, User.id.in_(assignee_ids))
    customer_names = {customer.id: customer.name for customer in customers}
    user_names = {user.id: user.name for user in users}
    responses: list[CollectionTaskResponse] = []
    for record in records:
        base = CollectionTaskResponse.model_validate(record)
        responses.append(
            base.model_copy(
                update={
                    "customer_name": customer_names.get(record.customer_id),
                    "assigned_to_name": user_names.get(record.assigned_to),
                }
            )
        )
    return responses


def _commit_response(
    record: CollectionTask,
    access: TenantScopedDataAccess,
    db: Session,
) -> CollectionTaskResponse:
    try:
        response = _enrich_responses([record], access)[0]
        db.commit()
    except (SQLAlchemyError, ValidationError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The task could not be saved.",
        ) from exc
    return response


@router.get("", response_model=list[CollectionTaskResponse])
def list_tasks(
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> list[CollectionTaskResponse]:
    records = TaskService(access, db).list_tasks(current_user=current_user)
    return _enrich_responses(records, access)


@router.post(
    "",
    response_model=CollectionTaskResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_task(
    payload: TaskCreateRequest,
    current_user: AuthenticatedUser = Depends(
        require_permission(Permission.ASSIGN_TASKS)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> CollectionTaskResponse:
    try:
        record = TaskService(access, db).create_task(
            current_user=current_user,
            recommendation_id=payload.recommendation_id,
            due_at=payload.due_at,
            assigned_to=payload.assigned_to,
            notes=payload.notes,
        )
    except (TaskUnavailableError, RecommendationUnavailableError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except TaskForbiddenError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except TaskConflictError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except TaskValidationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The task could not be saved.",
        ) from exc

    return _commit_response(record, access, db)


@router.patch("/{task_id}", response_model=CollectionTaskResponse)
def update_task(
    task_id: UUID,
    payload: TaskUpdateRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> CollectionTaskResponse:
    try:
        record = TaskService(access, db).update_task(
            current_user=current_user,
            task_id=task_id,
            updates=payload.model_dump(exclude_unset=True),
        )
    except TaskUnavailableError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except TaskForbiddenError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except TaskConflictError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except TaskValidationError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The task could not be saved.",
        ) from exc

    return _commit_response(record, access, db)
