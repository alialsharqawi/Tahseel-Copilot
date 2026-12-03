from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from sqlalchemy.orm import Session

from auth.dependencies import (
    AuthenticatedUser,
    enforce_recommendation_approval_role,
    get_accessible_customer,
)
from auth.permissions import Role
from db.models import (
    AgentRun,
    AuditLog,
    Customer,
    DraftVersion,
    Recommendation,
    User,
)
from db.tenant_access import TenantScopedDataAccess


RecommendationStatus = Literal["pending", "approved", "edited", "rejected"]
RecommendationAction = Literal[
    "CALL",
    "WHATSAPP",
    "EMAIL",
    "WAIT",
    "ESCALATE_TO_MANAGER",
    "TALK_TO_SALES_REP",
]
RECOMMENDATION_ACTIONS = frozenset(
    {
        "CALL",
        "WHATSAPP",
        "EMAIL",
        "WAIT",
        "ESCALATE_TO_MANAGER",
        "TALK_TO_SALES_REP",
    }
)


class RecommendationUnavailableError(ValueError):
    pass


class RecommendationDecisionConflictError(ValueError):
    pass


class RecommendationDraftUnavailableError(ValueError):
    pass


class RecommendationValidationError(ValueError):
    pass


class RecommendationService:
    def __init__(
        self,
        access: TenantScopedDataAccess,
        db: Session,
    ) -> None:
        self.access = access
        self.db = db

    def create_recommendation(
        self,
        *,
        actor_id: UUID,
        customer_id: UUID,
        agent_run_id: UUID,
        action: RecommendationAction,
        reasons: list[object],
        citations: list[object],
        requires_manager_review: bool,
    ) -> Recommendation:
        if not isinstance(action, str) or action not in RECOMMENDATION_ACTIONS:
            raise RecommendationValidationError("Recommendation action is invalid.")
        agent_run = self.access.get(AgentRun, agent_run_id)
        if agent_run is None:
            raise RecommendationUnavailableError("Agent run not found.")
        if agent_run.user_id != actor_id:
            raise RecommendationUnavailableError(
                "Agent run must belong to the authenticated actor."
            )
        if agent_run.run_type != "recommendation":
            raise RecommendationUnavailableError(
                "Agent run is not a recommendation run."
            )
        if not isinstance(agent_run.input, dict) or str(
            agent_run.input.get("customer_id")
        ) != str(customer_id):
            raise RecommendationUnavailableError(
                "Agent run must belong to the selected customer."
            )
        actor = self.access.get(User, actor_id)
        if actor is None:
            raise RecommendationUnavailableError("Actor not found.")
        try:
            actor_role = Role(actor.role)
        except ValueError as exc:
            raise RecommendationUnavailableError("Actor role is invalid.") from exc
        customer = self.access.get(Customer, customer_id)
        if customer is None:
            raise RecommendationUnavailableError("Customer not found.")
        get_accessible_customer(
            self.access,
            AuthenticatedUser(
                id=actor.id,
                tenant_id=actor.tenant_id,
                name=actor.name,
                email=actor.email,
                role=actor_role,
            ),
            customer_id,
        )

        with self.db.begin_nested():
            record = self.access.insert(
                Recommendation,
                {
                    "customer_id": customer_id,
                    "agent_run_id": agent_run_id,
                    "action": action,
                    "reasons": reasons,
                    "citations": citations,
                    "requires_manager_review": requires_manager_review,
                    "status": "pending",
                    "decided_by": None,
                    "decided_at": None,
                    "decision_reason": None,
                },
            )
            self.access.insert(
                AuditLog,
                {
                    "user_id": actor_id,
                    "action": "recommendation.created",
                    "entity_type": "recommendation",
                    "entity_id": str(record.id),
                    "before": None,
                    "after": self._recommendation_snapshot(record),
                },
            )
        return record

    def list_recommendations(
        self,
        *,
        current_user: AuthenticatedUser,
    ) -> list[Recommendation]:
        from auth.dependencies import list_accessible_customers

        customers = list_accessible_customers(self.access, current_user)
        customer_ids = [customer.id for customer in customers]
        if not customer_ids:
            return []
        return self.access.list(
            Recommendation,
            Recommendation.customer_id.in_(customer_ids),
            order_by=Recommendation.created_at.desc(),
        )

    def approve_recommendation(
        self,
        *,
        recommendation_id: UUID,
        current_user: AuthenticatedUser,
        edited_text: str | None = None,
        reason: str | None = None,
    ) -> Recommendation:
        if reason is not None and not isinstance(reason, str):
            raise RecommendationValidationError("Approval reason must be text.")
        normalized_reason = reason.strip() if reason is not None else None
        if edited_text is not None and not normalized_reason:
            raise RecommendationValidationError(
                "Approval reason must not be empty when edited text is supplied."
            )
        if edited_text is not None:
            normalized_text = edited_text.strip()
            if not normalized_text:
                raise RecommendationValidationError("Edited text must not be empty.")
        else:
            normalized_text = None

        recommendation = self._locked_pending_recommendation(recommendation_id)
        enforce_recommendation_approval_role(
            self.access,
            current_user,
            recommendation.customer_id,
            requires_manager_review=recommendation.requires_manager_review,
        )

        with self.db.begin_nested():
            draft: DraftVersion | None = None
            if edited_text is not None:
                draft = self._latest_draft(recommendation.id)
                if draft is None:
                    raise RecommendationDraftUnavailableError(
                        "An existing draft is required before edited text can be saved."
                    )
                before = self._recommendation_snapshot(recommendation, draft)
                draft.edited_text = normalized_text
                draft.edit_reason = normalized_reason
                recommendation.status = "edited"
            else:
                before = self._recommendation_snapshot(recommendation)
                recommendation.status = "approved"

            recommendation.decided_by = current_user.id
            recommendation.decided_at = datetime.now(timezone.utc)
            recommendation.decision_reason = normalized_reason
            self.db.flush()
            self._audit(
                actor_id=current_user.id,
                action=(
                    "recommendation.edited"
                    if recommendation.status == "edited"
                    else "recommendation.approved"
                ),
                recommendation=recommendation,
                before=before,
                draft=draft if edited_text is not None else None,
            )
            self.db.flush()
        return recommendation

    def reject_recommendation(
        self,
        *,
        recommendation_id: UUID,
        current_user: AuthenticatedUser,
        reason: str,
    ) -> Recommendation:
        if not isinstance(reason, str):
            raise RecommendationValidationError("Rejection reason must be text.")
        normalized_reason = reason.strip()
        if not normalized_reason:
            raise RecommendationValidationError("Rejection reason must not be empty.")
        recommendation = self._locked_pending_recommendation(recommendation_id)
        enforce_recommendation_approval_role(
            self.access,
            current_user,
            recommendation.customer_id,
            requires_manager_review=recommendation.requires_manager_review,
        )
        with self.db.begin_nested():
            before = self._recommendation_snapshot(recommendation)
            recommendation.status = "rejected"
            recommendation.decided_by = current_user.id
            recommendation.decided_at = datetime.now(timezone.utc)
            recommendation.decision_reason = normalized_reason
            self.db.flush()
            self._audit(
                actor_id=current_user.id,
                action="recommendation.rejected",
                recommendation=recommendation,
                before=before,
            )
            self.db.flush()
        return recommendation

    def _locked_pending_recommendation(
        self,
        recommendation_id: UUID,
    ) -> Recommendation:
        records = self.access.list(
            Recommendation,
            Recommendation.id == recommendation_id,
            for_update=True,
            limit=1,
        )
        if not records:
            raise RecommendationUnavailableError("Recommendation not found.")
        recommendation = records[0]
        if recommendation.status != "pending":
            raise RecommendationDecisionConflictError(
                "A decision has already been recorded for this recommendation."
            )
        return recommendation

    def _latest_draft(
        self,
        recommendation_id: UUID,
    ) -> DraftVersion | None:
        drafts = self.access.list(
            DraftVersion,
            DraftVersion.recommendation_id == recommendation_id,
            order_by=DraftVersion.created_at.desc(),
            limit=1,
        )
        return drafts[0] if drafts else None

    def _audit(
        self,
        *,
        actor_id: UUID,
        action: str,
        recommendation: Recommendation,
        before: dict[str, object],
        draft: DraftVersion | None = None,
    ) -> None:
        self.access.insert(
            AuditLog,
            {
                "user_id": actor_id,
                "action": action,
                "entity_type": "recommendation",
                "entity_id": str(recommendation.id),
                "before": before,
                "after": self._recommendation_snapshot(recommendation, draft),
            },
        )

    @staticmethod
    def _recommendation_snapshot(
        recommendation: Recommendation,
        draft: DraftVersion | None = None,
    ) -> dict[str, object]:
        snapshot: dict[str, object] = {
            "id": str(recommendation.id),
            "customer_id": str(recommendation.customer_id),
            "agent_run_id": str(recommendation.agent_run_id),
            "action": recommendation.action,
            "reasons": recommendation.reasons,
            "citations": recommendation.citations,
            "requires_manager_review": recommendation.requires_manager_review,
            "status": recommendation.status,
            "decided_by": (
                str(recommendation.decided_by)
                if recommendation.decided_by is not None
                else None
            ),
            "decided_at": (
                recommendation.decided_at.isoformat()
                if recommendation.decided_at is not None
                else None
            ),
            "decision_reason": recommendation.decision_reason,
        }
        if draft is not None:
            snapshot["draft"] = {
                "id": str(draft.id),
                "original_text": draft.original_text,
                "edited_text": draft.edited_text,
                "edit_reason": draft.edit_reason,
            }
        return snapshot


def require_approved_recommendation(
    access: TenantScopedDataAccess,
    current_user: AuthenticatedUser,
    recommendation_id: UUID,
    *,
    customer_id: UUID,
) -> Recommendation:
    """Reusable service-level guard for approved or edited recommendations."""
    records = access.list(
        Recommendation,
        Recommendation.id == recommendation_id,
        for_update=True,
    )
    if not records:
        raise RecommendationUnavailableError("Recommendation not found.")
    recommendation = records[0]
    if recommendation.customer_id != customer_id:
        raise RecommendationUnavailableError(
            "Recommendation does not belong to the selected customer."
        )
    if recommendation.status not in {"approved", "edited"}:
        raise RecommendationUnavailableError(
            "Recommendation must be approved or edited before execution."
        )
    enforce_recommendation_approval_role(
        access,
        current_user,
        customer_id,
        requires_manager_review=recommendation.requires_manager_review,
    )
    return recommendation


guard_approved_recommendation = require_approved_recommendation
