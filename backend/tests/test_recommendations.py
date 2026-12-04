from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from auth.dependencies import (
    AuthenticatedUser,
    get_current_user,
    get_tenant_access,
)
from auth.permissions import Role
from db.models import AgentRun, AuditLog, DraftVersion, Recommendation
from db.session import get_db
from db.tenant_access import TenantContext, TenantScopedDataAccess
from main import app
from services.recommendations import (
    RecommendationDecisionConflictError,
    RecommendationService,
    RecommendationUnavailableError,
    RecommendationValidationError,
    require_approved_recommendation,
)
from tests.test_auth_and_roles import InMemorySession, _seed_two_tenants


def _actor(data: dict[str, object], role_user: str) -> AuthenticatedUser:
    user = data[role_user]
    return AuthenticatedUser(
        id=user.id,
        tenant_id=user.tenant_id,
        name=user.name,
        email=user.email,
        role=Role(user.role),
    )


def _seed_recommendation(
    fake_db: InMemorySession,
    data: dict[str, object],
    *,
    tenant_user: str = "owner_a",
    customer_key: str = "cust_a1",
    status: str = "pending",
    requires_manager_review: bool = False,
) -> tuple[AgentRun, Recommendation, AuthenticatedUser]:
    actor = _actor(data, tenant_user)
    run = AgentRun(
        tenant_id=actor.tenant_id,
        user_id=actor.id,
        run_type="recommendation",
        input={"customer_id": str(data[customer_key].id)},
        output={"answer": "Synthetic recommendation"},
        tools_used=[],
        status="completed",
    )
    fake_db.add(run)
    recommendation = Recommendation(
        tenant_id=actor.tenant_id,
        customer_id=data[customer_key].id,
        agent_run_id=run.id,
        action="CALL",
        reasons=["synthetic reason"],
        citations=["synthetic citation"],
        requires_manager_review=requires_manager_review,
        status=status,
        decided_by=None,
        decided_at=None,
        decision_reason=None,
    )
    fake_db.add(recommendation)
    draft = DraftVersion(
        tenant_id=actor.tenant_id,
        recommendation_id=recommendation.id,
        tone="formal",
        original_text="Original draft",
        edited_text=None,
        edit_reason=None,
        check_result={"status": "allowed"},
        created_by=actor.id,
    )
    fake_db.add(draft)
    return run, recommendation, actor


def test_new_recommendation_is_pending_and_decision_fields_are_null() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    access = TenantScopedDataAccess(
        fake_db,
        TenantContext(data["tenant_a"].id),
    )
    _run, recommendation, actor = _seed_recommendation(fake_db, data)
    service = RecommendationService(access, fake_db)

    created = service.create_recommendation(
        actor_id=actor.id,
        customer_id=data["cust_a1"].id,
        agent_run_id=recommendation.agent_run_id,
        action="CALL",
        reasons=["reason"],
        citations=["citation"],
        requires_manager_review=False,
    )

    assert created.status == "pending"
    assert created.decided_by is None
    assert created.decided_at is None
    assert created.decision_reason is None
    audit = next(
        entry
        for entry in fake_db.tables[AuditLog]
        if entry.entity_id == str(created.id)
    )
    assert audit.after["agent_run_id"] == str(created.agent_run_id)
    assert audit.after["action"] == "CALL"
    assert audit.after["reasons"] == ["reason"]
    assert audit.after["citations"] == ["citation"]
    assert audit.after["requires_manager_review"] is False


def test_creation_requires_recommendation_run_for_selected_customer() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, actor = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(
        fake_db,
        TenantContext(data["tenant_a"].id),
    )
    service = RecommendationService(access, fake_db)

    with pytest.raises(RecommendationUnavailableError, match="selected customer"):
        service.create_recommendation(
            actor_id=actor.id,
            customer_id=data["cust_a2"].id,
            agent_run_id=recommendation.agent_run_id,
            action="CALL",
            reasons=["reason"],
            citations=["citation"],
            requires_manager_review=False,
        )

    _run, recommendation, actor = _seed_recommendation(fake_db, data)
    run = access.get(AgentRun, recommendation.agent_run_id)
    assert run is not None
    run.run_type = "draft"
    with pytest.raises(
        RecommendationUnavailableError, match="not a recommendation run"
    ):
        service.create_recommendation(
            actor_id=actor.id,
            customer_id=data["cust_a1"].id,
            agent_run_id=run.id,
            action="CALL",
            reasons=["reason"],
            citations=["citation"],
            requires_manager_review=False,
        )


def test_creation_rejects_action_outside_d36_vocabulary() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, actor = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(
        fake_db,
        TenantContext(data["tenant_a"].id),
    )

    with pytest.raises(RecommendationValidationError, match="action is invalid"):
        RecommendationService(access, fake_db).create_recommendation(
            actor_id=actor.id,
            customer_id=data["cust_a1"].id,
            agent_run_id=recommendation.agent_run_id,
            action="DELETE",  # type: ignore[arg-type]
            reasons=["reason"],
            citations=["citation"],
            requires_manager_review=False,
        )


def test_collector_cannot_create_recommendation_for_unassigned_customer() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    access = TenantScopedDataAccess(
        fake_db,
        TenantContext(data["tenant_a"].id),
    )
    collector = _actor(data, "collector_a1")
    run = AgentRun(
        tenant_id=data["tenant_a"].id,
        user_id=collector.id,
        run_type="recommendation",
        input={"customer_id": str(data["cust_a2"].id)},
        output={"answer": "Synthetic recommendation"},
        tools_used=[],
        status="completed",
    )
    fake_db.add(run)
    fake_db.flush()
    service = RecommendationService(access, fake_db)

    with pytest.raises(HTTPException) as error:
        service.create_recommendation(
            actor_id=collector.id,
            customer_id=data["cust_a2"].id,
            agent_run_id=run.id,
            action="CALL",
            reasons=["reason"],
            citations=["citation"],
            requires_manager_review=False,
        )
    assert error.value.status_code == 403


def test_listing_and_lookup_are_tenant_and_assignment_scoped() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run_a, rec_a, _owner_a = _seed_recommendation(fake_db, data)
    _run_a2, rec_a2, _owner_a2 = _seed_recommendation(
        fake_db,
        data,
        customer_key="cust_a2",
    )
    access_a = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    access_b = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_b"].id))
    collector_a = _actor(data, "collector_a1")

    listed = RecommendationService(access_a, fake_db).list_recommendations(
        current_user=collector_a,
    )
    assert [record.id for record in listed] == [rec_a.id]
    assert rec_a2.id not in {record.id for record in listed}

    listed_b = RecommendationService(access_b, fake_db).list_recommendations(
        current_user=_actor(data, "owner_b"),
    )
    assert listed_b == []
    assert access_b.get(Recommendation, rec_a.id) is None

    assert access_a.get(Recommendation, rec_a.id) is rec_a


@pytest.mark.parametrize(
    ("role_user", "requires_manager_review", "customer_key", "should_allow"),
    [
        ("collector_a1", False, "cust_a1", True),
        ("collector_a1", True, "cust_a1", False),
        ("collector_a1", False, "cust_a2", False),
        ("owner_a", True, "cust_a1", True),
        ("manager_a", True, "cust_a1", True),
    ],
)
def test_approval_authorization(
    role_user: str,
    requires_manager_review: bool,
    customer_key: str,
    should_allow: bool,
) -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, _owner = _seed_recommendation(
        fake_db,
        data,
        customer_key=customer_key,
        requires_manager_review=requires_manager_review,
    )
    actor = _actor(data, role_user)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = RecommendationService(access, fake_db)

    if should_allow:
        approved = service.approve_recommendation(
            recommendation_id=recommendation.id,
            current_user=actor,
        )
        assert approved.status == "approved"
        assert approved.decided_by == actor.id
        assert approved.decided_at is not None
    else:
        with pytest.raises(HTTPException) as error:
            service.approve_recommendation(
                recommendation_id=recommendation.id,
                current_user=actor,
            )
        assert error.value.status_code == 403


def test_approval_with_edit_preserves_original_and_repeated_decision_is_conflict() -> (
    None
):
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = RecommendationService(access, fake_db)

    edited = service.approve_recommendation(
        recommendation_id=recommendation.id,
        current_user=owner,
        edited_text="Edited draft",
        reason="Use a softer tone",
    )

    assert edited.status == "edited"
    draft = access.list(
        DraftVersion, DraftVersion.recommendation_id == recommendation.id
    )[0]
    assert draft.original_text == "Original draft"
    assert draft.edited_text == "Edited draft"
    assert draft.edit_reason == "Use a softer tone"
    assert edited.decision_reason == "Use a softer tone"
    assert edited.decided_by == owner.id
    assert edited.decided_at is not None

    audit = [
        record
        for record in fake_db.tables[AuditLog]
        if record.entity_id == str(recommendation.id)
        and record.action == "recommendation.edited"
    ]
    assert audit
    assert audit[-1].before["draft"]["original_text"] == "Original draft"
    assert audit[-1].before["draft"]["edited_text"] is None
    assert audit[-1].before["draft"]["edit_reason"] is None
    assert audit[-1].after["draft"]["original_text"] == "Original draft"
    assert audit[-1].after["draft"]["edited_text"] == "Edited draft"
    assert audit[-1].after["draft"]["edit_reason"] == "Use a softer tone"

    with pytest.raises(RecommendationDecisionConflictError):
        service.approve_recommendation(
            recommendation_id=recommendation.id,
            current_user=owner,
        )


def test_rejection_requires_reason_and_persists_audit_event() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = RecommendationService(access, fake_db)

    rejected = service.reject_recommendation(
        recommendation_id=recommendation.id,
        current_user=owner,
        reason="Customer is disputed",
    )

    assert rejected.status == "rejected"
    assert rejected.decision_reason == "Customer is disputed"
    assert rejected.decided_by == owner.id
    assert rejected.decided_at is not None
    draft = access.list(
        DraftVersion, DraftVersion.recommendation_id == recommendation.id
    )[0]
    assert draft.original_text == "Original draft"
    from db.models import AuditLog

    audit = [
        record
        for record in fake_db.tables[AuditLog]
        if record.entity_id == str(recommendation.id)
    ]
    assert audit
    assert audit[-1].action == "recommendation.rejected"


def test_collector_cannot_reject_manager_flagged_recommendation() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, _owner = _seed_recommendation(
        fake_db,
        data,
        requires_manager_review=True,
    )
    collector = _actor(data, "collector_a1")
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    audit_count = len(fake_db.tables[AuditLog])

    with pytest.raises(HTTPException) as error:
        RecommendationService(access, fake_db).reject_recommendation(
            recommendation_id=recommendation.id,
            current_user=collector,
            reason="Reject flagged recommendation",
        )

    assert error.value.status_code == 403
    assert recommendation.status == "pending"
    assert len(fake_db.tables[AuditLog]) == audit_count


@pytest.mark.parametrize("reason", ["", "   ", "\n\t"])
def test_rejection_rejects_invalid_reasons_before_mutation(reason: str) -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = RecommendationService(access, fake_db)

    audit_count = len(fake_db.tables[AuditLog])
    with pytest.raises(RecommendationValidationError):
        service.reject_recommendation(
            recommendation_id=recommendation.id,
            current_user=owner,
            reason=reason,
        )

    assert recommendation.status == "pending"
    assert recommendation.decided_by is None
    assert recommendation.decided_at is None
    assert recommendation.decision_reason is None
    assert len(fake_db.tables[AuditLog]) == audit_count


def test_rejection_rejects_non_text_reason_before_mutation() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = RecommendationService(access, fake_db)

    with pytest.raises(RecommendationValidationError):
        service.reject_recommendation(
            recommendation_id=recommendation.id,
            current_user=owner,
            reason=None,  # type: ignore[arg-type]
        )

    assert recommendation.status == "pending"


def test_rejection_trims_valid_reason() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = RecommendationService(access, fake_db)

    rejected = service.reject_recommendation(
        recommendation_id=recommendation.id,
        current_user=owner,
        reason="  Customer is disputed  ",
    )

    assert rejected.status == "rejected"
    assert rejected.decision_reason == "Customer is disputed"


def test_creation_rolls_back_when_audit_insert_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    owner = _actor(data, "owner_a")
    unrelated_customer = data["cust_a1"]
    unrelated_customer.name = "Unrelated caller change"

    run = AgentRun(
        tenant_id=owner.tenant_id,
        user_id=owner.id,
        run_type="recommendation",
        input={"customer_id": str(data["cust_a1"].id)},
        output={"answer": "Synthetic recommendation"},
        tools_used=[],
        status="completed",
    )
    fake_db.add(run)
    fake_db.flush()

    audit_insert_reached = False
    original_insert = TenantScopedDataAccess.insert

    def fail_audit_insert(
        self: TenantScopedDataAccess,
        model: type,
        values: dict,
    ) -> object:
        nonlocal audit_insert_reached
        if model is AuditLog:
            audit_insert_reached = True
            raise SQLAlchemyError("audit insert failed")
        return original_insert(self, model, values)

    monkeypatch.setattr(TenantScopedDataAccess, "insert", fail_audit_insert)
    service = RecommendationService(access, fake_db)
    with pytest.raises(SQLAlchemyError):
        service.create_recommendation(
            actor_id=owner.id,
            customer_id=data["cust_a1"].id,
            agent_run_id=run.id,
            action="CALL",
            reasons=["reason"],
            citations=["citation"],
            requires_manager_review=False,
        )

    assert audit_insert_reached
    assert fake_db.rollbacks == 0
    assert fake_db.tables[Recommendation] == []
    assert unrelated_customer.name == "Unrelated caller change"


def test_audit_insert_failure_rolls_back_decision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = RecommendationService(access, fake_db)

    original_insert = TenantScopedDataAccess.insert

    def fail_audit_insert(
        self: TenantScopedDataAccess,
        model: type,
        values: dict,
    ) -> object:
        if model is AuditLog:
            raise SQLAlchemyError("audit insert failed")
        return original_insert(self, model, values)

    monkeypatch.setattr(TenantScopedDataAccess, "insert", fail_audit_insert)
    with pytest.raises(SQLAlchemyError):
        service.approve_recommendation(
            recommendation_id=recommendation.id,
            current_user=owner,
        )
    assert recommendation.status == "pending"


@pytest.mark.parametrize(
    ("status", "allowed"),
    [
        ("pending", False),
        ("rejected", False),
        ("approved", True),
        ("edited", True),
    ],
)
def test_approval_guard_statuses(status: str, allowed: bool) -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, owner = _seed_recommendation(fake_db, data, status=status)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))

    if allowed:
        guarded = require_approved_recommendation(
            access,
            owner,
            recommendation.id,
            customer_id=recommendation.customer_id,
        )
        assert guarded.id == recommendation.id
    else:
        with pytest.raises(RecommendationUnavailableError):
            require_approved_recommendation(
                access,
                owner,
                recommendation.id,
                customer_id=recommendation.customer_id,
            )


def test_approval_guard_rejects_cross_tenant_and_assignment() -> None:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    _run, recommendation, owner = _seed_recommendation(
        fake_db,
        data,
        status="approved",
    )
    access_b = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_b"].id))

    with pytest.raises(RecommendationUnavailableError):
        require_approved_recommendation(
            access_b,
            _actor(data, "owner_b"),
            recommendation.id,
            customer_id=recommendation.customer_id,
        )

    access_a = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    collector = _actor(data, "collector_a1")
    assert collector.role == Role.COLLECTOR
    assert (
        require_approved_recommendation(
            access_a,
            collector,
            recommendation.id,
            customer_id=data["cust_a1"].id,
        ).id
        == recommendation.id
    )

    _run, unassigned_recommendation, _owner = _seed_recommendation(
        fake_db,
        data,
        customer_key="cust_a2",
        status="approved",
    )
    with pytest.raises(HTTPException) as error:
        require_approved_recommendation(
            access_a,
            collector,
            unassigned_recommendation.id,
            customer_id=data["cust_a2"].id,
        )
    assert error.value.status_code == 403


@pytest.fixture
def recommendation_api(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, InMemorySession, dict[str, object]]]:
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)

    def override_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = override_db

    try:
        with TestClient(app) as client:
            yield client, fake_db, data
    finally:
        app.dependency_overrides.clear()


def _set_api_actor(
    data: dict[str, object],
    role_user: str,
) -> AuthenticatedUser:
    return _actor(data, role_user)


def test_api_approval_rejection_and_repeated_decision(
    recommendation_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = recommendation_api
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))

    def current_user() -> AuthenticatedUser:
        return owner

    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[get_tenant_access] = lambda: access

    approved = client.post(
        f"/api/v1/collection/recommendations/{recommendation.id}/approve",
        json={"reason": "  Approved for collection  "},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["decision_reason"] == "Approved for collection"

    repeated = client.post(
        f"/api/v1/collection/recommendations/{recommendation.id}/approve",
        json={},
    )
    assert repeated.status_code == 409

    pending = _seed_recommendation(fake_db, data)[1]
    rejected = client.post(
        f"/api/v1/collection/recommendations/{pending.id}/reject",
        json={"reason": "  Customer is disputed  "},
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["decision_reason"] == "Customer is disputed"

    _run, editable, _owner = _seed_recommendation(fake_db, data)
    edited = client.post(
        f"/api/v1/collection/recommendations/{editable.id}/approve",
        json={
            "edited_text": "  Edited draft text  ",
            "reason": "  Use a firmer tone  ",
        },
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["status"] == "edited"
    assert edited.json()["decision_reason"] == "Use a firmer tone"
    assert edited.json()["drafts"][0]["original_text"] == "Original draft"
    assert edited.json()["drafts"][0]["edited_text"] == "Edited draft text"
    assert edited.json()["drafts"][0]["edit_reason"] == "Use a firmer tone"


def test_api_listing_batches_drafts_for_recommendations(
    recommendation_api: tuple[TestClient, InMemorySession, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, fake_db, data = recommendation_api
    _run, assigned, owner = _seed_recommendation(fake_db, data)
    _run, other, _owner = _seed_recommendation(
        fake_db,
        data,
        customer_key="cust_a2",
    )
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_tenant_access] = lambda: access
    original_list = access.list
    draft_queries = 0

    def track_draft_list(model, *conditions, **kwargs):
        nonlocal draft_queries
        if model is DraftVersion:
            draft_queries += 1
        return original_list(model, *conditions, **kwargs)

    monkeypatch.setattr(access, "list", track_draft_list)
    response = client.get("/api/v1/collection/recommendations")

    assert response.status_code == 200
    items = {item["id"]: item for item in response.json()}
    assert items[str(assigned.id)]["drafts"][0]["original_text"] == "Original draft"
    assert items[str(other.id)]["drafts"][0]["original_text"] == "Original draft"
    assert draft_queries == 1


def test_api_approve_commit_failure_returns_generic_error(
    recommendation_api: tuple[TestClient, InMemorySession, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, fake_db, data = recommendation_api
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_tenant_access] = lambda: access

    def fail_commit() -> None:
        raise SQLAlchemyError("secret database detail")

    monkeypatch.setattr(fake_db, "commit", fail_commit)
    response = client.post(
        f"/api/v1/collection/recommendations/{recommendation.id}/approve",
        json={},
    )

    assert response.status_code == 500
    assert (
        response.json()["detail"] == "The recommendation decision could not be saved."
    )
    assert "secret database detail" not in response.text
    assert fake_db.rollbacks == 1


def test_api_approve_response_validation_failure_rolls_back(
    recommendation_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = recommendation_api
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_tenant_access] = lambda: access
    draft = access.list(
        DraftVersion,
        DraftVersion.recommendation_id == recommendation.id,
    )[0]
    draft.tone = "unrecognized"

    response = client.post(
        f"/api/v1/collection/recommendations/{recommendation.id}/approve",
        json={},
    )

    assert response.status_code == 500
    assert (
        response.json()["detail"] == "The recommendation decision could not be saved."
    )
    assert fake_db.commits == 0
    assert fake_db.rollbacks == 1


@pytest.mark.parametrize("payload", [{"reason": ""}, {"reason": "   "}])
def test_api_rejection_rejects_invalid_reason(
    recommendation_api: tuple[TestClient, InMemorySession, dict[str, object]],
    payload: dict[str, str],
) -> None:
    client, fake_db, data = recommendation_api
    _run, recommendation, owner = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))

    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_tenant_access] = lambda: access

    response = client.post(
        f"/api/v1/collection/recommendations/{recommendation.id}/reject",
        json=payload,
    )
    assert response.status_code == 422
    assert recommendation.status == "pending"


def test_api_cross_tenant_and_unassigned_collector_are_denied(
    recommendation_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = recommendation_api
    _run, recommendation, _owner = _seed_recommendation(fake_db, data)

    collector = _set_api_actor(data, "collector_a1")
    access_a = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    app.dependency_overrides[get_current_user] = lambda: collector
    app.dependency_overrides[get_tenant_access] = lambda: access_a

    unassigned = _seed_recommendation(
        fake_db,
        data,
        customer_key="cust_a2",
    )[1]
    response = client.post(
        f"/api/v1/collection/recommendations/{unassigned.id}/approve",
        json={},
    )
    assert response.status_code == 403

    access_b = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_b"].id))
    owner_b = _set_api_actor(data, "owner_b")
    app.dependency_overrides[get_current_user] = lambda: owner_b
    app.dependency_overrides[get_tenant_access] = lambda: access_b
    cross_tenant = client.post(
        f"/api/v1/collection/recommendations/{recommendation.id}/approve",
        json={},
    )
    assert cross_tenant.status_code == 404


def test_api_flagged_recommendation_requires_manager(
    recommendation_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = recommendation_api
    _run, recommendation, _owner = _seed_recommendation(
        fake_db,
        data,
        requires_manager_review=True,
    )
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    collector = _set_api_actor(data, "collector_a1")
    app.dependency_overrides[get_current_user] = lambda: collector
    app.dependency_overrides[get_tenant_access] = lambda: access

    response = client.post(
        f"/api/v1/collection/recommendations/{recommendation.id}/approve",
        json={},
    )
    assert response.status_code == 403
