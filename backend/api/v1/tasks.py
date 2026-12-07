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
from db.models import CollectionTask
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


def _commit_response(
    record: CollectionTask,
    db: Session,
) -> CollectionTaskResponse:
    try:
        response = CollectionTaskResponse.model_validate(record)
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
    return [CollectionTaskResponse.model_validate(record) for record in records]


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

    return _commit_response(record, db)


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

    return _commit_response(record, db)
