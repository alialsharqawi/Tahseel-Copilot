from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from sqlalchemy.orm import Session

from auth.dependencies import (
    AuthenticatedUser,
    enforce_recommendation_approval_role,
    get_accessible_customer,
)
from auth.permissions import Role
from configuration.schemas import Tone
from core.receivables import calculate_receivables
from db.models import (
    AgentRun,
    AuditLog,
    Customer,
    DraftVersion,
    Invoice,
    Recommendation,
    User,
)
from db.tenant_access import TenantScopedDataAccess
from services.draft_generator import (
    DraftConfigurationError,
    DraftContentError,
    DraftFinancialDataError,
    DraftInvoiceNotFoundError,
    DraftUnavailableError,
    generate_customer_draft,
)
from services.draft_guardrails import check_draft_compliance, check_reminder_cap
from services.embeddings import EmbeddingError, MultilingualEmbeddingService
from services.financial_loader import (
    load_financial_data,
    load_tenant_settings,
    utc_today,
)
from services.llm_client import LLMClient, LLMConfigurationError, LLMRequestError
from services.memory_retrieval import recall_memory
from services.policy_retrieval import (
    PolicyConflictAnalysisError,
    PolicyRetrievalResult,
    retrieve_policy,
    retrieve_policy_with_conflict_check,
)
from services.priority import calculate_collection_queue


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

    RECENT_PENDING_DEDUP_SECONDS = 120

    def _find_recent_pending_duplicate(
        self,
        *,
        customer_id: UUID,
        report_date: date,
        include_draft: bool,
    ) -> Recommendation | None:
        """Return a very recent matching pending recommendation to prevent timeout/double-click duplicates."""
        try:
            self.access.list(
                Customer,
                Customer.id == customer_id,
                for_update=True,
                limit=1,
            )
        except TypeError:
            pass
        pending = self.access.list(
            Recommendation,
            Recommendation.customer_id == customer_id,
            Recommendation.status == "pending",
            order_by=Recommendation.created_at.desc(),
            limit=5,
        )
        now_utc = datetime.now(timezone.utc)
        cutoff = now_utc - timedelta(seconds=self.RECENT_PENDING_DEDUP_SECONDS)
        for rec in pending:
            created_at = getattr(rec, "created_at", None)
            if created_at is None:
                continue
            created_utc = (
                created_at.astimezone(timezone.utc)
                if created_at.tzinfo is not None
                else created_at.replace(tzinfo=timezone.utc)
            )
            if created_utc < cutoff:
                continue
            run = self.access.get(AgentRun, rec.agent_run_id)
            run_input = getattr(run, "input", None) if run is not None else None
            if not isinstance(run_input, dict):
                continue
            if run_input.get("report_date") != report_date.isoformat():
                continue
            if bool(run_input.get("include_draft", False)) != include_draft:
                continue
            return rec
        return None

    async def generate_recommendation(
        self,
        *,
        current_user: AuthenticatedUser,
        customer_id: UUID,
        embeddings: MultilingualEmbeddingService,
        report_date: date | None = None,
        include_draft: bool = False,
        requested_tone: Tone | None = None,
        invoice_id: UUID | None = None,
    ) -> Recommendation:
        """Generate and persist a grounded pending recommendation (+ draft when needed)."""
        customer = get_accessible_customer(self.access, current_user, customer_id)
        effective_report_date = report_date or utc_today()
        existing_pending = self._find_recent_pending_duplicate(
            customer_id=customer.id,
            report_date=effective_report_date,
            include_draft=include_draft,
        )
        if existing_pending is not None:
            return existing_pending
        settings = load_tenant_settings(self.access, fallback_default=True)
        financial_data = load_financial_data(
            self.access,
            effective_report_date,
            customer_ids=[customer.id],
            include_promises=True,
            settings=settings,
        )
        queue_items = calculate_collection_queue(
            self.access,
            [customer],
            effective_report_date,
            preloaded_settings=settings,
            preloaded_financial_data=financial_data,
        )
        queue_item = queue_items[0] if queue_items else None

        eligible_invoices = financial_data.invoices_by_customer.get(customer.id, ())
        has_disputed_invoices = any(
            inv.status == "disputed" for inv in eligible_invoices
        )

        receivables_by_number: dict[str, Any] = {}
        if financial_data.invoice_inputs:
            period_start = min(
                inv.invoice_date for inv in financial_data.invoice_inputs
            )
            receivables = calculate_receivables(
                invoices=list(financial_data.invoice_inputs),
                payments=list(financial_data.payment_inputs),
                report_date=effective_report_date,
                period_start=period_start,
                period_end=effective_report_date,
                opening_ar=None,
            )
            receivables_by_number = {
                row.invoice_number: row for row in receivables.invoice_results
            }

        agent_run = self.access.insert(
            AgentRun,
            {
                "user_id": current_user.id,
                "run_type": "recommendation",
                "input": {
                    "customer_id": str(customer.id),
                    "report_date": effective_report_date.isoformat(),
                    "include_draft": include_draft,
                },
                "output": None,
                "tools_used": [],
                "status": "running",
            },
        )

        tools_used = ["calculate_priority"]
        policy_query = _recommendation_policy_query(
            customer.tier,
            has_disputed_invoices=has_disputed_invoices,
        )
        policy_result = _empty_policy_result(policy_query)
        try:
            tools_used.append("retrieve_policy")
            try:
                async with LLMClient() as llm:
                    policy_result = await retrieve_policy_with_conflict_check(
                        policy_query,
                        self.access,
                        embeddings,
                        llm,
                        agent_run,
                        customer_id=customer.id,
                        as_of=effective_report_date,
                    )
            except (
                LLMConfigurationError,
                LLMRequestError,
                PolicyConflictAnalysisError,
            ):
                policy_result = retrieve_policy(
                    policy_query,
                    self.access,
                    embeddings,
                    customer_id=customer.id,
                    as_of=effective_report_date,
                )
        except EmbeddingError:
            policy_result = _empty_policy_result(policy_query)

        memories_used: list[dict[str, Any]] = []
        try:
            tools_used.append("recall_memory")
            memory_result = recall_memory(
                "payment agreement promise dispute contact preference",
                customer.id,
                self.access,
                embeddings,
            )
            memories_used = [
                memory.to_dict()
                for memory in memory_result.memories
                if not memory_result.no_relevant_memory_found
            ]
        except EmbeddingError:
            memories_used = []

        action: RecommendationAction
        reasons: list[object] = []
        triggered_manager_review = any(
            rule.outcome.get("requires_manager_review") is True
            for rule in policy_result.triggered_rules
        )
        if queue_item is not None:
            action = queue_item.suggested_action
            reasons.append(
                f"Risk level {queue_item.risk_level} (score {queue_item.risk_score}); "
                f"overdue exposure {format(queue_item.overdue_exposure, 'f')} EGP; "
                f"max {queue_item.max_days_overdue} days overdue."
            )
            for reason_code in queue_item.urgency_reasons:
                if reason_code != "default":
                    reasons.append(f"Urgency trigger: {reason_code}.")
            requires_manager = (
                queue_item.requires_manager_review
                or policy_result.requires_human_review
                or triggered_manager_review
            )
        elif has_disputed_invoices:
            action = "ESCALATE_TO_MANAGER"
            reasons.append(
                "Customer has disputed invoices requiring Finance Manager review."
            )
            requires_manager = True
        else:
            action = "WAIT"
            reasons.append(
                f"No overdue open invoices as of {effective_report_date.isoformat()}."
            )
            requires_manager = (
                policy_result.requires_human_review or triggered_manager_review
            )

        if has_disputed_invoices and queue_item is not None:
            reasons.append(
                "Account has at least one disputed invoice excluded from routine outreach."
            )
        for rule in policy_result.triggered_rules:
            reasons.append(
                f"Triggered policy rule '{rule.name}' "
                f"({rule.citation.document}, {rule.citation.section or 'general'})."
            )
        if policy_result.requires_human_review:
            reasons.append(
                "Conflicting policy passages or rules detected; requires human manager review."
            )

        cap_status = check_reminder_cap(
            self.access,
            customer.id,
            report_date=effective_report_date,
        )
        if cap_status.cap_reached:
            requires_manager = True
            reasons.append(
                f"Weekly reminder cap reached ({cap_status.recent_count}/{cap_status.cap} "
                f"reminders in the last {cap_status.window_days} days); "
                "requires Finance Manager review."
            )

        citations: list[object] = []
        seen_citations: set[tuple[Any, ...]] = set()
        for citation in [
            *(passage.citation for passage in policy_result.passages),
            *(rule.citation for rule in policy_result.triggered_rules),
            *policy_result.conflict_citations,
        ]:
            key = ("policy", citation.document, citation.section, citation.page)
            if key not in seen_citations:
                seen_citations.add(key)
                citations.append(
                    {
                        "document": citation.document,
                        "section": citation.section,
                        "page": citation.page,
                    }
                )
        for memory in memories_used:
            mem_id = memory.get("id")
            if isinstance(mem_id, str):
                key = ("customer_note", mem_id)
                if key not in seen_citations:
                    seen_citations.add(key)
                    citations.append({"type": "customer_note", "note_id": mem_id})

        policy_passages_payload = [
            {
                "document": passage.document,
                "section": passage.section,
                "content": passage.content,
                "relevance": passage.relevance,
                "citation": {
                    "document": passage.citation.document,
                    "section": passage.citation.section,
                    "page": passage.citation.page,
                },
            }
            for passage in policy_result.passages
        ]
        agent_run.tools_used = tools_used
        agent_run.status = "completed"
        agent_run.output = {
            "action": action,
            "policy_passages": policy_passages_payload,
            "memories_used": memories_used,
            "no_relevant_policy_found": policy_result.no_relevant_policy_found,
            "conflicting_policies": bool(policy_result.conflict_citations),
            "has_disputed_invoices": has_disputed_invoices,
            "reminder_cap_reached": cap_status.cap_reached,
        }
        self.db.flush()

        recommendation = self.create_recommendation(
            actor_id=current_user.id,
            customer_id=customer.id,
            agent_run_id=agent_run.id,
            action=action,
            reasons=reasons,
            citations=citations,
            requires_manager_review=requires_manager,
        )

        if include_draft or action in {"WHATSAPP", "EMAIL", "CALL"}:
            target = _select_draft_invoice(
                eligible_invoices=eligible_invoices,
                receivables_by_number=receivables_by_number,
                requested_invoice_id=invoice_id,
            )
            if target is not None:
                target_invoice, target_balance, target_days_overdue = target
                resolved_tone = _resolve_recommendation_tone(
                    requested_tone=requested_tone,
                    tier=customer.tier,
                    tier_defaults=settings.tone_defaults_by_tier,
                )
                draft_text: str | None = None
                check_result: dict[str, Any] = {
                    "status": "passed",
                    "source": "llm",
                    "invoice_id": str(target_invoice.id),
                    "invoice_number": target_invoice.invoice_number,
                }
                try:
                    async with LLMClient() as llm:
                        generated = await generate_customer_draft(
                            llm=llm,
                            embeddings=embeddings,
                            access=self.access,
                            user=current_user,
                            customer=customer,
                            invoice_id=target_invoice.id,
                            requested_tone=resolved_tone,
                            report_date=effective_report_date,
                            enforce_reminder_cap=False,
                        )
                    draft_text = generated.draft
                    resolved_tone = generated.tone
                except (
                    LLMConfigurationError,
                    LLMRequestError,
                    DraftConfigurationError,
                    DraftContentError,
                    DraftFinancialDataError,
                    DraftInvoiceNotFoundError,
                    DraftUnavailableError,
                    EmbeddingError,
                ):
                    draft_text = _grounded_arabic_template_fallback(
                        customer_name=customer.name,
                        invoice_number=target_invoice.invoice_number,
                        balance=target_balance,
                        due_date=target_invoice.due_date,
                        days_overdue=target_days_overdue,
                        tone=resolved_tone,
                    )
                    check_result = {
                        "status": "passed",
                        "source": "template_fallback",
                        "invoice_id": str(target_invoice.id),
                        "invoice_number": target_invoice.invoice_number,
                    }

                if draft_text:
                    self.access.insert(
                        DraftVersion,
                        {
                            "recommendation_id": recommendation.id,
                            "tone": resolved_tone,
                            "original_text": draft_text,
                            "edited_text": None,
                            "edit_reason": None,
                            "check_result": check_result,
                            "created_by": current_user.id,
                        },
                    )
                    self.db.flush()

        return recommendation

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
            compliance = check_draft_compliance(normalized_text)
            if not compliance.passed:
                categories = ", ".join(compliance.categories())
                raise RecommendationValidationError(
                    f"Edited draft failed compliance check ({categories})."
                )
        else:
            normalized_text = None

        recommendation = self._locked_recommendation(recommendation_id)
        enforce_recommendation_approval_role(
            self.access,
            current_user,
            recommendation.customer_id,
            requires_manager_review=recommendation.requires_manager_review,
        )
        if recommendation.status != "pending":
            raise RecommendationDecisionConflictError(
                "A decision has already been recorded for this recommendation."
            )
        self._enforce_dispute_approval_guard(recommendation)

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
        recommendation = self._locked_recommendation(recommendation_id)
        enforce_recommendation_approval_role(
            self.access,
            current_user,
            recommendation.customer_id,
            requires_manager_review=recommendation.requires_manager_review,
        )
        if recommendation.status != "pending":
            raise RecommendationDecisionConflictError(
                "A decision has already been recorded for this recommendation."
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

    def _enforce_dispute_approval_guard(
        self,
        recommendation: Recommendation,
    ) -> None:
        if recommendation.action == "ESCALATE_TO_MANAGER":
            return
        effective_date = utc_today()
        financial_data = load_financial_data(
            self.access,
            effective_date,
            customer_ids=[recommendation.customer_id],
            include_promises=False,
        )
        eligible_invoices = financial_data.eligible_invoices
        if not eligible_invoices:
            return

        disputed_ids = {
            str(inv.id) for inv in eligible_invoices if inv.status == "disputed"
        }
        disputed_numbers = {
            inv.invoice_number for inv in eligible_invoices if inv.status == "disputed"
        }
        if not disputed_ids:
            return

        latest_draft = self._latest_draft(recommendation.id)
        if latest_draft is not None and isinstance(latest_draft.check_result, dict):
            linked_id = latest_draft.check_result.get("invoice_id")
            linked_number = latest_draft.check_result.get("invoice_number")
            if (isinstance(linked_id, str) and linked_id in disputed_ids) or (
                isinstance(linked_number, str) and linked_number in disputed_numbers
            ):
                raise RecommendationDecisionConflictError(
                    "Follow-up is paused because the invoice linked to this "
                    "recommendation is disputed."
                )

        if financial_data.invoice_inputs:
            period_start = min(
                [
                    effective_date,
                    *(inv.invoice_date for inv in financial_data.invoice_inputs),
                ]
            )
            receivables = calculate_receivables(
                invoices=list(financial_data.invoice_inputs),
                payments=list(financial_data.payment_inputs),
                report_date=effective_date,
                period_start=period_start,
                period_end=effective_date,
                opening_ar=None,
            )
            has_non_disputed_overdue = any(
                not row.disputed
                and row.balance > Decimal("0")
                and row.days_overdue is not None
                and row.days_overdue > 0
                for row in receivables.invoice_results
            )
            if not has_non_disputed_overdue:
                raise RecommendationDecisionConflictError(
                    "Follow-up is paused because all overdue invoices for this "
                    "customer are disputed."
                )

    def _locked_recommendation(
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
        return records[0]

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


def _empty_policy_result(query: str) -> PolicyRetrievalResult:
    return PolicyRetrievalResult(
        query=query,
        passages=(),
        triggered_rules=(),
        no_relevant_policy_found=True,
        requires_human_review=False,
        conflict_citations=(),
    )


def _recommendation_policy_query(tier: str, *, has_disputed_invoices: bool) -> str:
    parts = ["collection escalation review policy"]
    if tier == "strategic":
        parts.append("strategic account sales coordination")
    if has_disputed_invoices:
        parts.append("disputed invoice pause review")
    return " ".join(parts)


def _resolve_recommendation_tone(
    *,
    requested_tone: Tone | None,
    tier: str,
    tier_defaults: dict[str, Tone] | None,
) -> Tone:
    if requested_tone is not None:
        return requested_tone
    if tier_defaults and tier in tier_defaults:
        return tier_defaults[tier]
    return "formal" if tier == "strategic" else "friendly"


def _select_draft_invoice(
    *,
    eligible_invoices: tuple[Invoice, ...],
    receivables_by_number: dict[str, Any],
    requested_invoice_id: UUID | None,
) -> tuple[Invoice, Decimal, int | None] | None:
    candidates: list[tuple[Invoice, Decimal, int | None]] = []
    for invoice in eligible_invoices:
        if invoice.status != "open":
            continue
        row = receivables_by_number.get(invoice.invoice_number)
        if row is None or row.balance <= Decimal("0"):
            continue
        if requested_invoice_id is not None and invoice.id == requested_invoice_id:
            return invoice, row.balance, row.days_overdue
        candidates.append((invoice, row.balance, row.days_overdue))
    if requested_invoice_id is not None or not candidates:
        return None
    candidates.sort(
        key=lambda item: (
            item[2] if item[2] is not None else -1,
            item[1],
            item[0].due_date,
        ),
        reverse=True,
    )
    return candidates[0]


def _grounded_arabic_template_fallback(
    *,
    customer_name: str,
    invoice_number: str,
    balance: Decimal,
    due_date: date,
    days_overdue: int | None,
    tone: Tone,
) -> str:
    balance_str = format(balance, "f")
    due_str = due_date.isoformat()
    overdue_clause = (
        f" (متأخرة {days_overdue} يومًا)"
        if days_overdue is not None and days_overdue > 0
        else ""
    )
    if tone == "formal":
        return (
            f"السادة {customer_name} المحترمون، تحية طيبة وبعد. "
            f"نود تذكيركم بأن الفاتورة رقم {invoice_number} برصيد مستحق {balance_str} EGP "
            f"وتاريخ استحقاق {due_str}{overdue_clause} لا تزال مفتوحة. "
            "نرجو التكرم بمراجعتها وإفادتنا بموعد السداد."
        )
    if tone == "firm":
        return (
            f"السادة {customer_name}، يرجى التكرم بسداد الرصيد المستحق للفاتورة رقم "
            f"{invoice_number} وقدره {balance_str} EGP، وتاريخ استحقاقها {due_str}"
            f"{overdue_clause}، وموافاتنا بتأكيد السداد في أقرب وقت."
        )
    return (
        f"تحية طيبة {customer_name}، نأمل أن تكونوا بخير. "
        f"نود تذكيركم بلطف بالفاتورة رقم {invoice_number} برصيد مستحق {balance_str} EGP "
        f"وتاريخ استحقاق {due_str}{overdue_clause}. "
        "يسعدنا تواصلكم لتأكيد موعد السداد."
    )
