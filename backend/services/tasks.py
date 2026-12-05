from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth.dependencies import AuthenticatedUser
from auth.permissions import Permission, Role, has_permission
from db.models import AuditLog, CollectionTask, Customer, Recommendation, User
from db.tenant_access import TenantScopedDataAccess
from services.recommendations import require_approved_recommendation

DUPLICATE_PENDING_TASK_INDEX = "uq_collection_tasks_tenant_recommendation_pending"

_MANAGER_UPDATABLE_FIELDS = frozenset(
    {"assigned_to", "priority", "due_at", "status", "notes"}
)
_COLLECTOR_UPDATABLE_FIELDS = frozenset({"status", "notes"})
_TASK_STATUSES = frozenset({"done", "cancelled"})
_TASK_PRIORITIES = frozenset({"HIGH", "MEDIUM", "LOW"})
_MAX_NOTES_LENGTH = 5000


class TaskUnavailableError(ValueError):
    pass


class TaskValidationError(ValueError):
    pass


class TaskConflictError(ValueError):
    pass


class TaskForbiddenError(ValueError):
    pass


class TaskService:
    def __init__(self, access: TenantScopedDataAccess, db: Session) -> None:
        self.access = access
        self.db = db

    def list_tasks(
        self,
        *,
        current_user: AuthenticatedUser,
    ) -> list[CollectionTask]:
        if has_permission(current_user.role, Permission.ASSIGN_TASKS):
            return self.access.list(
                CollectionTask,
                order_by=CollectionTask.created_at.desc(),
            )
        return self.access.list(
            CollectionTask,
            CollectionTask.assigned_to == current_user.id,
            order_by=CollectionTask.created_at.desc(),
        )

    def create_task(
        self,
        *,
        current_user: AuthenticatedUser,
        recommendation_id: UUID,
        due_at: datetime,
        assigned_to: UUID | None = None,
        notes: str | None = None,
    ) -> CollectionTask:
        if not has_permission(current_user.role, Permission.ASSIGN_TASKS):
            raise TaskForbiddenError("Only managers can create tasks.")

        recommendation = self.access.get(Recommendation, recommendation_id)
        if recommendation is None:
            raise TaskUnavailableError("Recommendation not found.")

        # Reuse the T-049 execution gate. The customer identity comes from the
        # stored recommendation, never from the request body.
        recommendation = require_approved_recommendation(
            self.access,
            current_user,
            recommendation_id,
            customer_id=recommendation.customer_id,
        )
        customer = self.access.get(Customer, recommendation.customer_id)
        if customer is None:
            raise TaskUnavailableError("Customer not found.")

        assignee_id = assigned_to or customer.assigned_collector
        if assignee_id is None:
            raise TaskValidationError(
                "A task requires an assigned collector; assign one to the customer first."
            )
        self._validate_assignee(assignee_id)

        normalized_due_at = self._normalize_due_at(due_at)
        normalized_notes = self._normalize_notes(notes)

        duplicate = self.access.list(
            CollectionTask,
            CollectionTask.recommendation_id == recommendation_id,
            CollectionTask.status == "pending",
            limit=1,
        )
        if duplicate:
            raise TaskConflictError(
                "An active task already exists for this recommendation."
            )

        priority = "HIGH" if recommendation.requires_manager_review else "MEDIUM"
        try:
            with self.db.begin_nested():
                record = self.access.insert(
                    CollectionTask,
                    {
                        "customer_id": recommendation.customer_id,
                        "recommendation_id": recommendation.id,
                        "assigned_to": assignee_id,
                        "priority": priority,
                        "action": recommendation.action,
                        "due_at": normalized_due_at,
                        "status": "pending",
                        "notes": normalized_notes,
                        "created_by": current_user.id,
                    },
                )
                self.access.insert(
                    AuditLog,
                    {
                        "user_id": current_user.id,
                        "action": "task.created",
                        "entity_type": "task",
                        "entity_id": str(record.id),
                        "before": None,
                        "after": self._task_snapshot(record),
                    },
                )
        except IntegrityError as exc:
            if self._is_duplicate_pending_task(exc):
                raise TaskConflictError(
                    "An active task already exists for this recommendation."
                ) from exc
            raise
        return record

    def update_task(
        self,
        *,
        current_user: AuthenticatedUser,
        task_id: UUID,
        updates: Mapping[str, Any],
    ) -> CollectionTask:
        if not updates:
            raise TaskValidationError("At least one field must be updated.")

        unknown_fields = set(updates) - _MANAGER_UPDATABLE_FIELDS
        if unknown_fields:
            raise TaskValidationError(
                f"Unsupported task fields: {', '.join(sorted(unknown_fields))}."
            )
        for field in ("assigned_to", "priority", "due_at", "status"):
            if field in updates and updates[field] is None:
                raise TaskValidationError(f"Task {field} cannot be null.")

        tasks = self.access.list(
            CollectionTask,
            CollectionTask.id == task_id,
            for_update=True,
            limit=1,
        )
        if not tasks:
            raise TaskUnavailableError("Task not found.")
        task = tasks[0]

        if not has_permission(current_user.role, Permission.ASSIGN_TASKS):
            if task.assigned_to != current_user.id:
                raise TaskForbiddenError(
                    "Collectors can only update tasks assigned to them."
                )
            forbidden = set(updates) - _COLLECTOR_UPDATABLE_FIELDS
            if forbidden:
                raise TaskForbiddenError(
                    "Collectors may update only task status and notes."
                )

        if task.status != "pending":
            raise TaskConflictError("Only pending tasks can be updated.")

        mutable_updates = dict(updates)
        if "assigned_to" in mutable_updates:
            self._validate_assignee(mutable_updates["assigned_to"])
        if "priority" in mutable_updates:
            if mutable_updates["priority"] not in _TASK_PRIORITIES:
                raise TaskValidationError("Task priority is invalid.")
        if "status" in mutable_updates:
            if mutable_updates["status"] not in _TASK_STATUSES:
                raise TaskValidationError("Task status is invalid.")
        if "due_at" in mutable_updates:
            mutable_updates["due_at"] = self._normalize_due_at(
                mutable_updates["due_at"]
            )
        if "notes" in mutable_updates:
            mutable_updates["notes"] = self._normalize_notes(mutable_updates["notes"])

        before = self._task_snapshot(task)
        with self.db.begin_nested():
            for field, value in mutable_updates.items():
                setattr(task, field, value)
            self.db.flush()
            self.access.insert(
                AuditLog,
                {
                    "user_id": current_user.id,
                    "action": "task.updated",
                    "entity_type": "task",
                    "entity_id": str(task.id),
                    "before": before,
                    "after": self._task_snapshot(task),
                },
            )
            self.db.flush()
        return task

    def _validate_assignee(self, assignee_id: UUID) -> User:
        assignee = self.access.get(User, assignee_id)
        if assignee is None:
            raise TaskValidationError("Assigned user was not found in this tenant.")
        if assignee.role != Role.COLLECTOR.value:
            raise TaskValidationError("Tasks can only be assigned to Collectors.")
        return assignee

    @staticmethod
    def _normalize_due_at(due_at: datetime) -> datetime:
        if due_at.tzinfo is None or due_at.utcoffset() is None:
            raise TaskValidationError("Task due date must include a timezone offset.")
        return due_at.astimezone(timezone.utc)

    @staticmethod
    def _normalize_notes(notes: str | None) -> str | None:
        if notes is None:
            return None
        if not isinstance(notes, str):
            raise TaskValidationError("Task notes must be text.")
        normalized = notes.strip()
        if not normalized:
            return None
        if len(normalized) > _MAX_NOTES_LENGTH:
            raise TaskValidationError(
                f"Task notes must be at most {_MAX_NOTES_LENGTH} characters."
            )
        return normalized

    @staticmethod
    def _is_duplicate_pending_task(exc: IntegrityError) -> bool:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        return constraint == DUPLICATE_PENDING_TASK_INDEX

    @staticmethod
    def _task_snapshot(task: CollectionTask) -> dict[str, object]:
        # Task notes are human-authored text. Record only whether notes exist so
        # the audit trail does not duplicate potentially sensitive content.
        return {
            "id": str(task.id),
            "customer_id": str(task.customer_id),
            "recommendation_id": str(task.recommendation_id),
            "assigned_to": str(task.assigned_to),
            "priority": task.priority,
            "action": task.action,
            "due_at": task.due_at.isoformat(),
            "status": task.status,
            "notes_present": task.notes is not None,
            "created_by": str(task.created_by),
            "created_at": (
                task.created_at.isoformat() if task.created_at is not None else None
            ),
        }
