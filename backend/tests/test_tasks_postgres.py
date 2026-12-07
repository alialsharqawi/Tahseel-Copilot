from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from auth.dependencies import AuthenticatedUser, get_current_user, get_tenant_access
from auth.permissions import Role
from db.models import (
    AgentRun,
    AuditLog,
    CollectionTask,
    Customer,
    Recommendation,
    Tenant,
    User,
)
from db.session import get_db
from db.tenant_access import TenantContext, TenantScopedDataAccess
from main import app
from services.recommendations import RecommendationUnavailableError
from services.tasks import TaskForbiddenError, TaskService, TaskUnavailableError

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = BACKEND_DIR / "alembic.ini"


@pytest.fixture(scope="module")
def postgres_engine() -> Engine:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run T-050 PostgreSQL tests.")

    previous_database_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = database_url
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            database_name = connection.execute(
                text("SELECT current_database()")
            ).scalar_one()
        if database_name != "tahseel_test":
            pytest.skip(
                "TEST_DATABASE_URL must point to database 'tahseel_test'; "
                f"refused database '{database_name}'."
            )

        command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")
        yield engine
    finally:
        engine.dispose()
        if previous_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_database_url


def _seed_context(
    session: Session,
) -> SimpleNamespace:
    suffix = uuid4().hex
    tenant_a = Tenant(name=f"T050 A {suffix}", industry="distribution")
    tenant_b = Tenant(name=f"T050 B {suffix}", industry="distribution")
    session.add_all([tenant_a, tenant_b])
    session.flush()

    owner_a = User(
        tenant_id=tenant_a.id,
        name="T050 Owner",
        email=f"t050-owner-{suffix}@example.synthetic",
        password_hash="synthetic-test-hash",
        role=Role.OWNER.value,
    )
    manager_a = User(
        tenant_id=tenant_a.id,
        name="T050 Manager",
        email=f"t050-manager-{suffix}@example.synthetic",
        password_hash="synthetic-test-hash",
        role=Role.FINANCE_MANAGER.value,
    )
    collector_a1 = User(
        tenant_id=tenant_a.id,
        name="T050 Collector One",
        email=f"t050-collector-1-{suffix}@example.synthetic",
        password_hash="synthetic-test-hash",
        role=Role.COLLECTOR.value,
    )
    collector_a2 = User(
        tenant_id=tenant_a.id,
        name="T050 Collector Two",
        email=f"t050-collector-2-{suffix}@example.synthetic",
        password_hash="synthetic-test-hash",
        role=Role.COLLECTOR.value,
    )
    owner_b = User(
        tenant_id=tenant_b.id,
        name="T050 Other Owner",
        email=f"t050-other-owner-{suffix}@example.synthetic",
        password_hash="synthetic-test-hash",
        role=Role.OWNER.value,
    )
    session.add_all([owner_a, manager_a, collector_a1, collector_a2, owner_b])
    session.flush()

    customer = Customer(
        tenant_id=tenant_a.id,
        name="T050 Customer",
        payment_terms="Net 30",
        tier="regular",
        assigned_collector=collector_a1.id,
        status="active",
    )
    session.add(customer)
    session.flush()

    run = AgentRun(
        tenant_id=tenant_a.id,
        user_id=owner_a.id,
        run_type="recommendation",
        input={"customer_id": str(customer.id)},
        output={"answer": "Synthetic recommendation"},
        tools_used=[],
        status="completed",
    )
    session.add(run)
    session.flush()

    recommendation = Recommendation(
        tenant_id=tenant_a.id,
        customer_id=customer.id,
        agent_run_id=run.id,
        action="CALL",
        reasons=["synthetic reason"],
        citations=["synthetic citation"],
        requires_manager_review=False,
        status="approved",
        decided_by=owner_a.id,
        decided_at=datetime.now(timezone.utc),
        decision_reason="Synthetic approval",
    )
    session.add(recommendation)
    session.flush()

    return SimpleNamespace(
        tenant_a_id=tenant_a.id,
        tenant_b_id=tenant_b.id,
        owner_a_id=owner_a.id,
        manager_a_id=manager_a.id,
        collector_a1_id=collector_a1.id,
        collector_a2_id=collector_a2.id,
        owner_b_id=owner_b.id,
        customer_id=customer.id,
        run_id=run.id,
        recommendation_id=recommendation.id,
    )


def _cleanup(engine: Engine, tenant_ids: list[UUID]) -> None:
    with engine.begin() as connection:
        for tenant_id in tenant_ids:
            connection.execute(
                text("DELETE FROM audit_logs WHERE tenant_id = :tenant_id"),
                {"tenant_id": tenant_id},
            )
            connection.execute(
                text("DELETE FROM collection_tasks WHERE tenant_id = :tenant_id"),
                {"tenant_id": tenant_id},
            )
            connection.execute(
                text("DELETE FROM recommendations WHERE tenant_id = :tenant_id"),
                {"tenant_id": tenant_id},
            )
            connection.execute(
                text("DELETE FROM agent_runs WHERE tenant_id = :tenant_id"),
                {"tenant_id": tenant_id},
            )
            connection.execute(
                text("DELETE FROM customers WHERE tenant_id = :tenant_id"),
                {"tenant_id": tenant_id},
            )
            connection.execute(
                text("DELETE FROM users WHERE tenant_id = :tenant_id"),
                {"tenant_id": tenant_id},
            )
            connection.execute(
                text("DELETE FROM tenants WHERE id = :tenant_id"),
                {"tenant_id": tenant_id},
            )


@pytest.fixture
def task_context(postgres_engine: Engine) -> SimpleNamespace:
    with Session(postgres_engine) as session:
        context = _seed_context(session)
        session.commit()
    try:
        yield context
    finally:
        _cleanup(postgres_engine, [context.tenant_a_id, context.tenant_b_id])


def _actor(context: SimpleNamespace, name: str, role: Role) -> AuthenticatedUser:
    user_id = getattr(context, f"{name}_id")
    tenant_id = context.tenant_b_id if name == "owner_b" else context.tenant_a_id
    return AuthenticatedUser(
        id=user_id,
        tenant_id=tenant_id,
        name="Synthetic User",
        email="synthetic@example.synthetic",
        role=role,
    )


def _audit_failure_trigger(session: Session) -> tuple[str, str]:
    suffix = uuid4().hex
    function_name = f"t050_audit_fail_{suffix}"
    trigger_name = f"t050_audit_fail_trigger_{suffix}"
    session.execute(
        text(
            f"""
            CREATE FUNCTION {function_name}() RETURNS trigger
            LANGUAGE plpgsql
            AS $$
            BEGIN
                RAISE EXCEPTION 'forced T-050 audit insertion failure'
                    USING ERRCODE = 'P0001';
            END;
            $$;
            """
        )
    )
    session.execute(
        text(
            f"""
            CREATE TRIGGER {trigger_name}
            BEFORE INSERT ON audit_logs
            FOR EACH ROW
            EXECUTE FUNCTION {function_name}();
            """
        )
    )
    session.commit()
    return trigger_name, function_name


def _drop_audit_failure_trigger(
    engine: Engine,
    trigger_name: str,
    function_name: str,
) -> None:
    with engine.begin() as connection:
        connection.execute(
            text(f"DROP TRIGGER IF EXISTS {trigger_name} ON audit_logs;")
        )
        connection.execute(text(f"DROP FUNCTION IF EXISTS {function_name}();"))


def test_create_task_persists_derived_fields_and_audit(
    postgres_engine: Engine,
    task_context: SimpleNamespace,
) -> None:
    with Session(postgres_engine) as session:
        access = TenantScopedDataAccess(
            session,
            TenantContext(task_context.tenant_a_id),
        )
        service = TaskService(access, session)
        record = service.create_task(
            current_user=_actor(task_context, "owner_a", Role.OWNER),
            recommendation_id=task_context.recommendation_id,
            due_at=datetime.now(timezone.utc) + timedelta(days=5),
            notes="Synthetic task note",
        )
        session.commit()

        assert record.customer_id == task_context.customer_id
        assert record.action == "CALL"
        assert record.priority == "MEDIUM"
        assert record.assigned_to == task_context.collector_a1_id
        assert record.status == "pending"
        assert record.notes == "Synthetic task note"
        assert record.created_by == task_context.owner_a_id

        audit = session.query(AuditLog).filter_by(entity_id=str(record.id)).one()
        assert audit.action == "task.created"
        assert audit.after["notes_present"] is True
        assert "notes" not in audit.after
        assert "Synthetic task note" not in str(audit.after)


def test_edited_recommendation_is_executable(
    postgres_engine: Engine,
    task_context: SimpleNamespace,
) -> None:
    with Session(postgres_engine) as session:
        recommendation = session.get(
            Recommendation,
            task_context.recommendation_id,
        )
        recommendation.status = "edited"
        session.commit()

        access = TenantScopedDataAccess(
            session,
            TenantContext(task_context.tenant_a_id),
        )
        record = TaskService(access, session).create_task(
            current_user=_actor(task_context, "manager_a", Role.FINANCE_MANAGER),
            recommendation_id=task_context.recommendation_id,
            due_at=datetime.now(timezone.utc) + timedelta(days=5),
        )
        session.commit()

        assert record.status == "pending"


@pytest.mark.parametrize("status", ["pending", "rejected"])
def test_unapproved_recommendation_cannot_create_task(
    postgres_engine: Engine,
    task_context: SimpleNamespace,
    status: str,
) -> None:
    with Session(postgres_engine) as session:
        recommendation = session.get(
            Recommendation,
            task_context.recommendation_id,
        )
        recommendation.status = status
        session.commit()

        access = TenantScopedDataAccess(
            session,
            TenantContext(task_context.tenant_a_id),
        )
        service = TaskService(access, session)
        with pytest.raises(RecommendationUnavailableError):
            service.create_task(
                current_user=_actor(task_context, "owner_a", Role.OWNER),
                recommendation_id=task_context.recommendation_id,
                due_at=datetime.now(timezone.utc) + timedelta(days=5),
            )
        assert (
            session.query(CollectionTask)
            .filter(CollectionTask.tenant_id == task_context.tenant_a_id)
            .count()
            == 0
        )


def test_database_index_blocks_a_second_pending_task(
    postgres_engine: Engine,
    task_context: SimpleNamespace,
) -> None:
    due_at = datetime.now(timezone.utc) + timedelta(days=5)
    with Session(postgres_engine) as session:
        access = TenantScopedDataAccess(
            session,
            TenantContext(task_context.tenant_a_id),
        )
        TaskService(access, session).create_task(
            current_user=_actor(task_context, "owner_a", Role.OWNER),
            recommendation_id=task_context.recommendation_id,
            due_at=due_at,
        )
        session.commit()

    with Session(postgres_engine) as session:
        session.add(
            CollectionTask(
                tenant_id=task_context.tenant_a_id,
                customer_id=task_context.customer_id,
                recommendation_id=task_context.recommendation_id,
                assigned_to=task_context.collector_a1_id,
                priority="MEDIUM",
                action="CALL",
                due_at=due_at,
                status="pending",
                notes=None,
                created_by=task_context.owner_a_id,
            )
        )
        with pytest.raises(IntegrityError):
            session.flush()
        session.rollback()


def test_audit_failure_rolls_back_task(
    postgres_engine: Engine,
    task_context: SimpleNamespace,
) -> None:
    trigger_name: str | None = None
    function_name: str | None = None
    try:
        with Session(postgres_engine) as session:
            trigger_name, function_name = _audit_failure_trigger(session)
            access = TenantScopedDataAccess(
                session,
                TenantContext(task_context.tenant_a_id),
            )
            service = TaskService(access, session)

            with pytest.raises(SQLAlchemyError):
                service.create_task(
                    current_user=_actor(task_context, "owner_a", Role.OWNER),
                    recommendation_id=task_context.recommendation_id,
                    due_at=datetime.now(timezone.utc) + timedelta(days=5),
                )

            session.rollback()
            assert (
                session.query(CollectionTask)
                .filter(CollectionTask.tenant_id == task_context.tenant_a_id)
                .count()
                == 0
            )
    finally:
        if trigger_name is not None and function_name is not None:
            _drop_audit_failure_trigger(
                postgres_engine,
                trigger_name,
                function_name,
            )


def test_tenant_isolation_and_collector_ownership(
    postgres_engine: Engine,
    task_context: SimpleNamespace,
) -> None:
    due_at = datetime.now(timezone.utc) + timedelta(days=5)
    with Session(postgres_engine) as session:
        access_a = TenantScopedDataAccess(
            session,
            TenantContext(task_context.tenant_a_id),
        )
        task = TaskService(access_a, session).create_task(
            current_user=_actor(task_context, "owner_a", Role.OWNER),
            recommendation_id=task_context.recommendation_id,
            due_at=due_at,
        )
        session.commit()
        task_id = task.id

    with Session(postgres_engine) as session:
        access_b = TenantScopedDataAccess(
            session,
            TenantContext(task_context.tenant_b_id),
        )
        assert access_b.list(CollectionTask) == []

        with pytest.raises(TaskUnavailableError):
            TaskService(access_b, session).update_task(
                current_user=_actor(task_context, "owner_b", Role.OWNER),
                task_id=task_id,
                updates={"status": "done"},
            )

        access_a = TenantScopedDataAccess(
            session,
            TenantContext(task_context.tenant_a_id),
        )
        with pytest.raises(TaskForbiddenError):
            TaskService(access_a, session).update_task(
                current_user=_actor(task_context, "collector_a2", Role.COLLECTOR),
                task_id=task_id,
                updates={"status": "done"},
            )

        updated = TaskService(access_a, session).update_task(
            current_user=_actor(task_context, "collector_a1", Role.COLLECTOR),
            task_id=task_id,
            updates={"status": "done", "notes": "Completed by owner collector"},
        )
        session.commit()

        assert updated.status == "done"
        assert updated.notes == "Completed by owner collector"


def test_audit_logs_api_postgres_ordering_filtering_limit_and_user_names(
    postgres_engine: Engine,
    task_context: SimpleNamespace,
) -> None:
    base_time = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)
    with Session(postgres_engine) as session:
        session.add_all(
            [
                AuditLog(
                    tenant_id=task_context.tenant_a_id,
                    user_id=task_context.owner_a_id,
                    action="task.created",
                    entity_type="task",
                    entity_id="pg-1",
                    before=None,
                    after={"status": "pending"},
                    created_at=base_time,
                ),
                AuditLog(
                    tenant_id=task_context.tenant_a_id,
                    user_id=task_context.manager_a_id,
                    action="task.updated",
                    entity_type="task",
                    entity_id="pg-1",
                    before={"status": "pending"},
                    after={"status": "done"},
                    created_at=base_time + timedelta(minutes=1),
                ),
                AuditLog(
                    tenant_id=task_context.tenant_a_id,
                    user_id=task_context.manager_a_id,
                    action="recommendation.approved",
                    entity_type="recommendation",
                    entity_id="pg-rec-1",
                    before=None,
                    after={"status": "approved"},
                    created_at=base_time + timedelta(minutes=2),
                ),
                AuditLog(
                    tenant_id=task_context.tenant_b_id,
                    user_id=task_context.owner_b_id,
                    action="task.created",
                    entity_type="task",
                    entity_id="pg-b-secret",
                    before=None,
                    after={"status": "pending"},
                    created_at=base_time + timedelta(minutes=3),
                ),
            ]
        )
        session.commit()

    with Session(postgres_engine) as session:
        access_a = TenantScopedDataAccess(
            session,
            TenantContext(task_context.tenant_a_id),
        )
        manager = _actor(task_context, "manager_a", Role.FINANCE_MANAGER)
        app.dependency_overrides[get_current_user] = lambda: manager
        app.dependency_overrides[get_tenant_access] = lambda: access_a
        app.dependency_overrides[get_db] = lambda: session
        try:
            with TestClient(app) as client:
                all_logs = client.get("/api/v1/audit-logs")
                assert all_logs.status_code == 200, all_logs.text
                rows = all_logs.json()
                assert [row["action"] for row in rows] == [
                    "recommendation.approved",
                    "task.updated",
                    "task.created",
                ]
                assert [row["user_name"] for row in rows] == [
                    "T050 Manager",
                    "T050 Manager",
                    "T050 Owner",
                ]
                assert "pg-b-secret" not in all_logs.text

                limited = client.get("/api/v1/audit-logs?limit=2")
                assert limited.status_code == 200, limited.text
                assert [row["action"] for row in limited.json()] == [
                    "recommendation.approved",
                    "task.updated",
                ]

                by_action = client.get("/api/v1/audit-logs?action=task.updated")
                assert by_action.status_code == 200, by_action.text
                assert len(by_action.json()) == 1
                assert by_action.json()[0]["entity_id"] == "pg-1"

                by_entity = client.get("/api/v1/audit-logs?entity_type=task&limit=1")
                assert by_entity.status_code == 200, by_entity.text
                assert [row["action"] for row in by_entity.json()] == ["task.updated"]

                assert client.get("/api/v1/audit-logs?limit=0").status_code == 422
                assert client.get("/api/v1/audit-logs?limit=501").status_code == 422
        finally:
            app.dependency_overrides.clear()
