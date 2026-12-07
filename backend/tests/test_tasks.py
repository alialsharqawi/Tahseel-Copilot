from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from auth.dependencies import (
    AuthenticatedUser,
    get_current_user,
    get_tenant_access,
)
from auth.permissions import Role
from db.models import AgentRun, AuditLog, CollectionTask, Recommendation, User
from db.session import get_db
from db.tenant_access import TenantContext, TenantScopedDataAccess
from main import app
from services.tasks import (
    DUPLICATE_PENDING_TASK_INDEX,
    TaskConflictError,
    TaskService,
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


def _use_actor(
    fake_db: InMemorySession,
    data: dict[str, object],
    role_user: str,
) -> tuple[AuthenticatedUser, TenantScopedDataAccess]:
    actor = _actor(data, role_user)
    access = TenantScopedDataAccess(fake_db, TenantContext(actor.tenant_id))

    def current_user() -> AuthenticatedUser:
        return actor

    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[get_tenant_access] = lambda: access
    return actor, access


def _seed_recommendation(
    fake_db: InMemorySession,
    data: dict[str, object],
    *,
    tenant_user: str = "owner_a",
    customer_key: str = "cust_a1",
    status: str = "approved",
    requires_manager_review: bool = False,
) -> Recommendation:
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
    return recommendation


@pytest.fixture
def task_api() -> Iterator[tuple[TestClient, InMemorySession, dict[str, object]]]:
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


def _create_payload(
    recommendation: Recommendation, **extra: object
) -> dict[str, object]:
    payload: dict[str, object] = {
        "recommendation_id": str(recommendation.id),
        "due_at": (datetime.now(timezone.utc) + timedelta(days=3)).isoformat(),
    }
    payload.update(extra)
    return payload


def _create_task(
    client: TestClient,
    fake_db: InMemorySession,
    data: dict[str, object],
    recommendation: Recommendation,
    *,
    actor: str = "owner_a",
    **extra: object,
) -> dict[str, object]:
    _use_actor(fake_db, data, actor)
    response = client.post(
        "/api/v1/tasks",
        json=_create_payload(recommendation, **extra),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_task_derives_customer_action_and_priority(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)

    body = _create_task(
        client,
        fake_db,
        data,
        recommendation,
        notes="  Call the finance contact after noon  ",
    )

    assert body["customer_id"] == str(data["cust_a1"].id)
    assert body["recommendation_id"] == str(recommendation.id)
    assert body["action"] == "CALL"
    assert body["priority"] == "MEDIUM"
    assert body["assigned_to"] == str(data["collector_a1"].id)
    assert body["status"] == "pending"
    assert body["notes"] == "Call the finance contact after noon"
    assert body["created_by"] == str(data["owner_a"].id)

    audits = fake_db.tables[AuditLog]
    assert len(audits) == 1
    event = audits[0]
    assert event.action == "task.created"
    assert event.entity_type == "task"
    assert event.entity_id == str(body["id"])
    assert event.before is None
    assert event.after["notes_present"] is True
    assert "notes" not in event.after
    assert "finance contact" not in str(event.after)


def test_create_task_uses_high_priority_for_manager_review(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(
        fake_db,
        data,
        requires_manager_review=True,
    )

    body = _create_task(client, fake_db, data, recommendation)

    assert body["priority"] == "HIGH"


def test_create_task_supports_collector_override_and_finance_manager_creator(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)

    body = _create_task(
        client,
        fake_db,
        data,
        recommendation,
        actor="manager_a",
        assigned_to=str(data["collector_a2"].id),
    )

    assert body["assigned_to"] == str(data["collector_a2"].id)
    assert body["created_by"] == str(data["manager_a"].id)

    audits = fake_db.tables[AuditLog]
    assert audits[-1].user_id == data["manager_a"].id


def test_create_task_allows_edited_recommendation(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data, status="edited")

    body = _create_task(client, fake_db, data, recommendation)

    assert body["status"] == "pending"


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_create_task_rejects_unapproved_recommendation(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
    status: str,
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data, status=status)
    _use_actor(fake_db, data, "owner_a")

    response = client.post(
        "/api/v1/tasks",
        json=_create_payload(recommendation),
    )

    assert response.status_code == 404
    assert response.json()["detail"] == (
        "Recommendation must be approved or edited before execution."
    )
    assert fake_db.tables[CollectionTask] == []


def test_create_task_cannot_use_another_tenants_recommendation(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(
        fake_db,
        data,
        tenant_user="owner_b",
        customer_key="cust_b1",
    )
    _use_actor(fake_db, data, "owner_a")

    response = client.post(
        "/api/v1/tasks",
        json=_create_payload(recommendation),
    )

    assert response.status_code == 404
    assert fake_db.tables[CollectionTask] == []


def test_create_task_prevents_duplicate_pending_tasks(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    created = _create_task(client, fake_db, data, recommendation)

    duplicate = client.post("/api/v1/tasks", json=_create_payload(recommendation))
    assert duplicate.status_code == 409

    completed = client.patch(
        f"/api/v1/tasks/{created['id']}",
        json={"status": "done"},
    )
    assert completed.status_code == 200, completed.text

    replacement = client.post("/api/v1/tasks", json=_create_payload(recommendation))
    assert replacement.status_code == 201, replacement.text


def test_collector_cannot_create_tasks(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    _use_actor(fake_db, data, "collector_a1")

    response = client.post(
        "/api/v1/tasks",
        json=_create_payload(recommendation),
    )

    assert response.status_code == 403
    assert fake_db.tables[CollectionTask] == []


def test_create_task_validates_assignee_and_server_derived_fields(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    _use_actor(fake_db, data, "owner_a")

    non_collector = client.post(
        "/api/v1/tasks",
        json=_create_payload(
            recommendation,
            assigned_to=str(data["manager_a"].id),
        ),
    )
    assert non_collector.status_code == 422

    unknown_user = client.post(
        "/api/v1/tasks",
        json=_create_payload(recommendation, assigned_to=str(data["cust_a1"].id)),
    )
    assert unknown_user.status_code == 422

    collector_b = User(
        tenant_id=data["tenant_b"].id,
        name="Collector B1",
        email="collector.b1@example.synthetic",
        password_hash="synthetic-test-hash",
        role=Role.COLLECTOR.value,
    )
    fake_db.add(collector_b)
    cross_tenant_collector = client.post(
        "/api/v1/tasks",
        json=_create_payload(recommendation, assigned_to=str(collector_b.id)),
    )
    assert cross_tenant_collector.status_code == 422

    forged_customer = client.post(
        "/api/v1/tasks",
        json=_create_payload(recommendation, customer_id=str(data["cust_a2"].id)),
    )
    assert forged_customer.status_code == 422

    naive_due_at = client.post(
        "/api/v1/tasks",
        json={
            "recommendation_id": str(recommendation.id),
            "due_at": "2030-01-01T10:00:00",
        },
    )
    assert naive_due_at.status_code == 422


def test_create_task_requires_a_collector_when_customer_has_none(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(
        fake_db,
        data,
        customer_key="cust_a_unassigned",
    )
    _use_actor(fake_db, data, "owner_a")

    response = client.post(
        "/api/v1/tasks",
        json=_create_payload(recommendation),
    )

    assert response.status_code == 422
    assert "assigned collector" in response.json()["detail"]


def test_task_list_is_role_and_tenant_scoped(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    created = _create_task(client, fake_db, data, recommendation)

    _use_actor(fake_db, data, "manager_a")
    assert [item["id"] for item in client.get("/api/v1/tasks").json()] == [
        created["id"]
    ]

    _use_actor(fake_db, data, "collector_a1")
    assert [item["id"] for item in client.get("/api/v1/tasks").json()] == [
        created["id"]
    ]

    _use_actor(fake_db, data, "collector_a2")
    assert client.get("/api/v1/tasks").json() == []

    _use_actor(fake_db, data, "owner_b")
    assert client.get("/api/v1/tasks").json() == []


def test_manager_can_update_assignment_priority_due_date_status_and_notes(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    created = _create_task(client, fake_db, data, recommendation)
    _use_actor(fake_db, data, "manager_a")
    due_at = datetime.now(timezone.utc) + timedelta(days=10)

    response = client.patch(
        f"/api/v1/tasks/{created['id']}",
        json={
            "assigned_to": str(data["collector_a2"].id),
            "priority": "HIGH",
            "due_at": due_at.isoformat(),
            "status": "done",
            "notes": "  Resolved on the call  ",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["assigned_to"] == str(data["collector_a2"].id)
    assert body["priority"] == "HIGH"
    assert body["status"] == "done"
    assert body["notes"] == "Resolved on the call"

    audit = fake_db.tables[AuditLog][-1]
    assert audit.action == "task.updated"
    assert audit.before["status"] == "pending"
    assert audit.after["status"] == "done"
    assert audit.after["notes_present"] is True
    assert "Resolved on the call" not in str(audit.after)


def test_collector_can_update_only_own_task_status_and_notes(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    created = _create_task(client, fake_db, data, recommendation)

    _use_actor(fake_db, data, "collector_a2")
    other_task = client.patch(
        f"/api/v1/tasks/{created['id']}",
        json={"status": "done"},
    )
    assert other_task.status_code == 403

    _use_actor(fake_db, data, "collector_a1")
    for forbidden_payload in (
        {"priority": "HIGH"},
        {"assigned_to": str(data["collector_a2"].id)},
        {"due_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()},
    ):
        forbidden_change = client.patch(
            f"/api/v1/tasks/{created['id']}",
            json=forbidden_payload,
        )
        assert forbidden_change.status_code == 403

    assert (
        client.patch(
            f"/api/v1/tasks/{created['id']}",
            json={},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/tasks/{created['id']}",
            json={"status": None},
        ).status_code
        == 422
    )

    own_update = client.patch(
        f"/api/v1/tasks/{created['id']}",
        json={"status": "done", "notes": "Customer paid"},
    )
    assert own_update.status_code == 200, own_update.text
    assert own_update.json()["status"] == "done"
    assert own_update.json()["notes"] == "Customer paid"


def test_terminal_task_cannot_be_updated_again(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    created = _create_task(client, fake_db, data, recommendation)

    done = client.patch(
        f"/api/v1/tasks/{created['id']}",
        json={"status": "cancelled"},
    )
    assert done.status_code == 200, done.text

    repeated = client.patch(
        f"/api/v1/tasks/{created['id']}",
        json={"notes": "late note"},
    )
    assert repeated.status_code == 409


def test_task_update_is_tenant_scoped(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    created = _create_task(client, fake_db, data, recommendation)

    _use_actor(fake_db, data, "owner_b")
    response = client.patch(
        f"/api/v1/tasks/{created['id']}",
        json={"status": "done"},
    )

    assert response.status_code == 404


def test_audit_log_api_is_manager_only_and_tenant_scoped(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    created = _create_task(client, fake_db, data, recommendation)

    _use_actor(fake_db, data, "collector_a1")
    assert client.get("/api/v1/audit-logs").status_code == 403

    _use_actor(fake_db, data, "manager_a")
    manager_logs = client.get("/api/v1/audit-logs")
    assert manager_logs.status_code == 200, manager_logs.text
    assert [event["entity_id"] for event in manager_logs.json()] == [created["id"]]
    assert manager_logs.json()[0]["action"] == "task.created"
    assert manager_logs.json()[0]["user_name"] == "Owner A"

    _use_actor(fake_db, data, "owner_b")
    assert client.get("/api/v1/audit-logs").json() == []


def test_audit_log_api_filters_limits_and_resolves_user_names(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    created = _create_task(client, fake_db, data, recommendation, actor="owner_a")

    _use_actor(fake_db, data, "manager_a")
    updated = client.patch(
        f"/api/v1/tasks/{created['id']}",
        json={"status": "done"},
    )
    assert updated.status_code == 200, updated.text

    extra_audit = AuditLog(
        tenant_id=data["tenant_a"].id,
        user_id=data["manager_a"].id,
        action="recommendation.approved",
        entity_type="recommendation",
        entity_id=str(recommendation.id),
        before=None,
        after={"status": "approved"},
    )
    fake_db.add(extra_audit)

    # Set distinct created_at timestamps so ordering and limit=1 are deterministic.
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    tenant_a_audits = [
        entry
        for entry in fake_db.tables[AuditLog]
        if entry.tenant_id == data["tenant_a"].id
    ]
    for offset, entry in enumerate(tenant_a_audits):
        entry.created_at = t0 + timedelta(minutes=offset)

    filtered_action = client.get("/api/v1/audit-logs?action=%20task.updated%20")
    assert filtered_action.status_code == 200, filtered_action.text
    assert len(filtered_action.json()) == 1
    assert filtered_action.json()[0]["action"] == "task.updated"
    assert filtered_action.json()[0]["user_name"] == "Manager A"

    filtered_entity = client.get("/api/v1/audit-logs?entity_type=recommendation")
    assert filtered_entity.status_code == 200, filtered_entity.text
    assert [row["action"] for row in filtered_entity.json()] == [
        "recommendation.approved"
    ]
    assert filtered_entity.json()[0]["user_name"] == "Manager A"

    combined = client.get("/api/v1/audit-logs?action=task.created&entity_type=task")
    assert combined.status_code == 200, combined.text
    assert len(combined.json()) == 1
    assert combined.json()[0]["user_name"] == "Owner A"

    limited = client.get("/api/v1/audit-logs?limit=1")
    assert limited.status_code == 200, limited.text
    assert [row["action"] for row in limited.json()] == ["recommendation.approved"]

    assert client.get("/api/v1/audit-logs?limit=0").status_code == 422
    assert client.get("/api/v1/audit-logs?limit=501").status_code == 422


def test_task_api_rolls_back_session_on_error_responses(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    created = _create_task(client, fake_db, data, recommendation)

    rollbacks_before = fake_db.rollbacks
    _use_actor(fake_db, data, "owner_a")
    duplicate = client.post("/api/v1/tasks", json=_create_payload(recommendation))
    assert duplicate.status_code == 409
    assert fake_db.rollbacks == rollbacks_before + 1

    _use_actor(fake_db, data, "collector_a1")
    forbidden_patch = client.patch(
        f"/api/v1/tasks/{created['id']}",
        json={"assigned_to": str(data["collector_a2"].id)},
    )
    assert forbidden_patch.status_code == 403
    assert fake_db.rollbacks == rollbacks_before + 2


def test_audit_failure_rolls_back_task_creation() -> None:
    class FailingAuditSession(InMemorySession):
        def add(self, record: object) -> None:
            if isinstance(record, AuditLog):
                raise SQLAlchemyError("forced audit failure")
            super().add(record)

    fake_db = FailingAuditSession()
    data = _seed_two_tenants(fake_db)
    recommendation = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = TaskService(access, fake_db)
    actor = _actor(data, "owner_a")

    with pytest.raises(SQLAlchemyError):
        service.create_task(
            current_user=actor,
            recommendation_id=recommendation.id,
            due_at=datetime.now(timezone.utc) + timedelta(days=3),
        )

    assert fake_db.tables[CollectionTask] == []


def test_service_duplicate_error_is_domain_specific(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
) -> None:
    _client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = TaskService(access, fake_db)
    actor = _actor(data, "owner_a")
    due_at = datetime.now(timezone.utc) + timedelta(days=3)

    service.create_task(
        current_user=actor,
        recommendation_id=recommendation.id,
        due_at=due_at,
    )

    with pytest.raises(TaskConflictError):
        service.create_task(
            current_user=actor,
            recommendation_id=recommendation.id,
            due_at=due_at,
        )


class _FakeDiagnostic:
    def __init__(self, constraint_name: str) -> None:
        self.constraint_name = constraint_name


class _FakeDatabaseError(Exception):
    def __init__(self, constraint_name: str) -> None:
        super().__init__("forced integrity error")
        self.diag = _FakeDiagnostic(constraint_name)


def _integrity_error(constraint_name: str) -> IntegrityError:
    return IntegrityError(
        "INSERT INTO collection_tasks",
        {},
        _FakeDatabaseError(constraint_name),
    )


def test_duplicate_integrity_error_maps_to_task_conflict(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = TaskService(access, fake_db)
    actor = _actor(data, "owner_a")

    def fail_insert(*_args: object, **_kwargs: object) -> None:
        raise _integrity_error(DUPLICATE_PENDING_TASK_INDEX)

    monkeypatch.setattr(access, "insert", fail_insert)

    with pytest.raises(TaskConflictError):
        service.create_task(
            current_user=actor,
            recommendation_id=recommendation.id,
            due_at=datetime.now(timezone.utc) + timedelta(days=3),
        )

    assert fake_db.tables[CollectionTask] == []


def test_unrelated_integrity_error_is_not_masked_as_duplicate(
    task_api: tuple[TestClient, InMemorySession, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _client, fake_db, data = task_api
    recommendation = _seed_recommendation(fake_db, data)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    service = TaskService(access, fake_db)
    actor = _actor(data, "owner_a")

    def fail_insert(*_args: object, **_kwargs: object) -> None:
        raise _integrity_error("some_other_constraint")

    monkeypatch.setattr(access, "insert", fail_insert)

    with pytest.raises(IntegrityError):
        service.create_task(
            current_user=actor,
            recommendation_id=recommendation.id,
            due_at=datetime.now(timezone.utc) + timedelta(days=3),
        )

    assert fake_db.tables[CollectionTask] == []
