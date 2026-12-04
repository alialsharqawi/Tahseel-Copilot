from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy import create_engine

from auth.dependencies import AuthenticatedUser
from auth.permissions import Role
from db.models import (
    AgentRun,
    AuditLog,
    Customer,
    Recommendation,
    Tenant,
    User,
)
from db.tenant_access import TenantContext, TenantScopedDataAccess
from services.recommendations import (
    RecommendationDecisionConflictError,
    RecommendationService,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = BACKEND_DIR / "alembic.ini"


@pytest.fixture(scope="module")
def postgres_engine() -> Engine:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run T-049 PostgreSQL tests.")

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


def _seed_tenant_data(
    session: Session,
) -> tuple[Tenant, User, Customer, AgentRun]:
    tenant = Tenant(name=f"T049 {uuid4().hex}", industry="distribution")
    session.add(tenant)
    session.flush()

    owner = User(
        tenant_id=tenant.id,
        name="T049 Owner",
        email=f"t049-owner-{uuid4().hex}@example.synthetic",
        password_hash="synthetic-test-hash",
        role=Role.OWNER.value,
    )
    session.add(owner)
    session.flush()

    customer = Customer(
        tenant_id=tenant.id,
        name="T049 Customer",
        payment_terms="Net 30",
        tier="regular",
        assigned_collector=owner.id,
        status="active",
    )
    session.add(customer)
    session.flush()

    run = AgentRun(
        tenant_id=tenant.id,
        user_id=owner.id,
        run_type="recommendation",
        input={"customer_id": str(customer.id)},
        output={"answer": "Synthetic recommendation"},
        tools_used=[],
        status="completed",
    )
    session.add(run)
    session.flush()
    return tenant, owner, customer, run


def _seed_pending_recommendation(
    session: Session,
) -> tuple[Tenant, User, Customer, AgentRun, Recommendation]:
    tenant, owner, customer, run = _seed_tenant_data(session)
    recommendation = Recommendation(
        tenant_id=tenant.id,
        customer_id=customer.id,
        agent_run_id=run.id,
        action="CALL",
        reasons=["synthetic reason"],
        citations=["synthetic citation"],
        requires_manager_review=False,
        status="pending",
        decided_by=None,
        decided_at=None,
        decision_reason=None,
    )
    session.add(recommendation)
    session.flush()
    return tenant, owner, customer, run, recommendation


def _actor(owner: User) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=owner.id,
        tenant_id=owner.tenant_id,
        name=owner.name,
        email=owner.email,
        role=Role.OWNER,
    )


def _install_audit_failure_trigger(
    session: Session,
) -> tuple[str, str]:
    suffix = uuid4().hex
    function_name = f"t049_audit_fail_{suffix}"
    trigger_name = f"t049_audit_fail_trigger_{suffix}"
    try:
        session.execute(
            text(
                f"""
                CREATE FUNCTION {function_name}() RETURNS trigger
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    RAISE EXCEPTION 'forced T-049 audit insertion failure'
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
    except Exception:
        session.rollback()
        with session.bind.begin() as connection:
            connection.execute(
                text(f"DROP TRIGGER IF EXISTS {trigger_name} ON audit_logs;")
            )
            connection.execute(text(f"DROP FUNCTION IF EXISTS {function_name}();"))
        raise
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


def _cleanup_tenant(engine: Engine, tenant_id: UUID) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("DELETE FROM audit_logs WHERE tenant_id = :tenant_id"),
            {"tenant_id": tenant_id},
        )
        connection.execute(
            text("DELETE FROM draft_versions WHERE tenant_id = :tenant_id"),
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


def _cleanup_trigger_and_tenant(
    engine: Engine,
    tenant_id: UUID | None,
    trigger_name: str | None,
    function_name: str | None,
) -> None:
    cleanup_errors: list[str] = []

    if trigger_name is not None and function_name is not None:
        try:
            _drop_audit_failure_trigger(engine, trigger_name, function_name)
        except Exception as exc:
            cleanup_errors.append(
                f"trigger/function cleanup failed: {type(exc).__name__}: {exc}"
            )

    if tenant_id is not None:
        try:
            _cleanup_tenant(engine, tenant_id)
        except Exception as exc:
            cleanup_errors.append(f"tenant cleanup failed: {type(exc).__name__}: {exc}")

    if cleanup_errors:
        raise RuntimeError("; ".join(cleanup_errors))


def test_creation_audit_failure_rolls_back_savepoint(
    postgres_engine: Engine,
) -> None:
    tenant_id: UUID | None = None
    trigger_name: str | None = None
    function_name: str | None = None
    try:
        with Session(postgres_engine) as seed_session:
            tenant, owner, customer, run = _seed_tenant_data(seed_session)
            tenant_id = tenant.id
            seed_session.commit()

            trigger_name, function_name = _install_audit_failure_trigger(seed_session)

            customer.name = "Unrelated pre-savepoint change"
            seed_session.flush()
            access = TenantScopedDataAccess(
                seed_session,
                TenantContext(tenant.id),
            )
            service = RecommendationService(access, seed_session)

            with pytest.raises(SQLAlchemyError):
                service.create_recommendation(
                    actor_id=owner.id,
                    customer_id=customer.id,
                    agent_run_id=run.id,
                    action="CALL",
                    reasons=["reason"],
                    citations=["citation"],
                    requires_manager_review=False,
                )

            seed_session.expire_all()
            remaining_recommendations = (
                seed_session.query(Recommendation)
                .filter(Recommendation.tenant_id == tenant.id)
                .filter(Recommendation.agent_run_id == run.id)
                .all()
            )
            remaining_audit = (
                seed_session.query(AuditLog)
                .filter(AuditLog.tenant_id == tenant.id)
                .filter(AuditLog.action == "recommendation.created")
                .all()
            )
            unrelated_customer = seed_session.get(Customer, customer.id)

            assert remaining_recommendations == []
            assert remaining_audit == []
            assert unrelated_customer is not None
            assert unrelated_customer.name == "Unrelated pre-savepoint change"
            seed_session.commit()
    finally:
        _cleanup_trigger_and_tenant(
            postgres_engine,
            tenant_id,
            trigger_name,
            function_name,
        )


@pytest.mark.parametrize(
    ("service_method", "expected_action"),
    [
        ("approve", "recommendation.approved"),
        ("reject", "recommendation.rejected"),
    ],
)
def test_decision_audit_failure_rolls_back_savepoint(
    postgres_engine: Engine,
    service_method: str,
    expected_action: str,
) -> None:
    tenant_id: UUID | None = None
    trigger_name: str | None = None
    function_name: str | None = None
    try:
        with Session(postgres_engine) as seed_session:
            tenant, owner, customer, run, recommendation = _seed_pending_recommendation(
                seed_session
            )
            tenant_id = tenant.id
            seed_session.commit()

            trigger_name, function_name = _install_audit_failure_trigger(seed_session)

            access = TenantScopedDataAccess(
                seed_session,
                TenantContext(tenant.id),
            )
            service = RecommendationService(access, seed_session)
            actor = _actor(owner)

            with pytest.raises(SQLAlchemyError):
                if service_method == "approve":
                    service.approve_recommendation(
                        recommendation_id=recommendation.id,
                        current_user=actor,
                    )
                else:
                    service.reject_recommendation(
                        recommendation_id=recommendation.id,
                        current_user=actor,
                        reason="  Customer is disputed  ",
                    )

            seed_session.expire_all()
            persisted = seed_session.get(Recommendation, recommendation.id)
            remaining_audit = (
                seed_session.query(AuditLog)
                .filter(AuditLog.tenant_id == tenant.id)
                .filter(AuditLog.entity_id == str(recommendation.id))
                .filter(AuditLog.action == expected_action)
                .all()
            )

            assert persisted is not None
            assert persisted.status == "pending"
            assert persisted.decided_by is None
            assert persisted.decided_at is None
            assert persisted.decision_reason is None
            assert remaining_audit == []
            seed_session.commit()
    finally:
        _cleanup_trigger_and_tenant(
            postgres_engine,
            tenant_id,
            trigger_name,
            function_name,
        )


def test_concurrent_decisions_lock_then_one_conflict(
    postgres_engine: Engine,
) -> None:
    tenant_id: UUID | None = None
    session_a: Session | None = None
    session_b: Session | None = None
    lock_confirmed = Event()
    allow_session_a_commit = Event()
    session_a_pid_ready = Event()
    session_b_pid_ready = Event()
    session_a_pid: int | None = None
    session_b_pid: int | None = None
    results: dict[str, str] = {}
    thread_a: threading.Thread | None = None
    thread_b: threading.Thread | None = None
    thread_a_started = False
    thread_b_started = False
    worker_stuck = False

    try:
        with Session(postgres_engine) as seed_session:
            tenant, owner, customer, run, recommendation = _seed_pending_recommendation(
                seed_session
            )
            tenant_id = tenant.id
            recommendation_id = recommendation.id
            actor = _actor(owner)
            tenant_uuid = tenant.id
            owner_uuid = owner.id
            seed_session.commit()

        def decide_session_a() -> None:
            nonlocal session_a, session_a_pid
            try:
                session_a = Session(postgres_engine)
                session_a_pid = session_a.execute(
                    text("SELECT pg_backend_pid()")
                ).scalar_one()
                session_a_pid_ready.set()
                access = TenantScopedDataAccess(
                    session_a,
                    TenantContext(tenant_uuid),
                )
                service = RecommendationService(access, session_a)
                results["a"] = (
                    "approved"
                    if service.approve_recommendation(
                        recommendation_id=recommendation_id,
                        current_user=actor,
                    ).status
                    == "approved"
                    else "unexpected"
                )
                session_a.commit()
            except Exception as exc:
                if session_a is not None:
                    session_a.rollback()
                results["a_error"] = f"{type(exc).__name__}: {exc}"

        def decide_session_b() -> None:
            nonlocal session_b, session_b_pid
            try:
                session_b = Session(postgres_engine)
                session_b_pid = session_b.execute(
                    text("SELECT pg_backend_pid()")
                ).scalar_one()
                session_b_pid_ready.set()
                access = TenantScopedDataAccess(
                    session_b,
                    TenantContext(tenant_uuid),
                )
                service = RecommendationService(access, session_b)
                try:
                    service.approve_recommendation(
                        recommendation_id=recommendation_id,
                        current_user=actor,
                    )
                    session_b.commit()
                    results["b"] = "approved"
                except RecommendationDecisionConflictError as exc:
                    session_b.rollback()
                    results["b"] = "conflict"
                    results["b_detail"] = str(exc)
            except Exception as exc:
                if session_b is not None:
                    session_b.rollback()
                results["b_error"] = f"{type(exc).__name__}: {exc}"

        def after_cursor_execute(
            conn,
            _cursor,
            statement,
            _parameters,
            _context,
            _executemany,
        ) -> None:
            if (
                not lock_confirmed.is_set()
                and "FOR UPDATE" in statement.upper()
                and "RECOMMENDATIONS" in statement.upper()
            ):
                current_pid = conn.exec_driver_sql("SELECT pg_backend_pid()").scalar()
                if current_pid == session_a_pid:
                    lock_confirmed.set()
                    if not allow_session_a_commit.wait(timeout=15):
                        raise RuntimeError(
                            "Timed out waiting to release Session A row lock."
                        )

        event.listen(
            postgres_engine,
            "after_cursor_execute",
            after_cursor_execute,
        )

        thread_a = threading.Thread(
            target=decide_session_a,
            name="t049-session-a",
        )
        thread_b = threading.Thread(
            target=decide_session_b,
            name="t049-session-b",
        )
        thread_a_started = False
        thread_b_started = False

        try:
            thread_a.start()
            thread_a_started = True
            assert session_a_pid_ready.wait(timeout=10)
            assert session_a_pid is not None
            assert lock_confirmed.wait(timeout=10)

            thread_b.start()
            thread_b_started = True
            assert session_b_pid_ready.wait(timeout=10)
            assert session_b_pid is not None

            observer_pid = session_b_pid
            waiting_confirmed = False
            deadline = time.monotonic() + 10
            with Session(postgres_engine) as observer:
                while time.monotonic() < deadline:
                    wait_state = observer.execute(
                        text(
                            """
                            SELECT wait_event_type, pg_blocking_pids(pid)
                            FROM pg_stat_activity
                            WHERE pid = :pid
                            """
                        ),
                        {"pid": observer_pid},
                    ).one_or_none()
                    if wait_state is not None:
                        wait_event_type, blocking_pids = wait_state
                    else:
                        wait_event_type, blocking_pids = None, []
                    if wait_event_type == "Lock" and session_a_pid in blocking_pids:
                        waiting_confirmed = True
                        break
                    Event().wait(0.05)

            assert waiting_confirmed

            allow_session_a_commit.set()
            thread_a.join(timeout=15)
            thread_b.join(timeout=15)

            assert not thread_a.is_alive()
            assert not thread_b.is_alive()
            assert "a_error" not in results
            assert "b_error" not in results
            assert results["a"] == "approved"
            assert results["b"] == "conflict"

            with Session(postgres_engine) as verify_session:
                persisted = verify_session.get(
                    Recommendation,
                    recommendation_id,
                )
                decision_audit_count = verify_session.execute(
                    text(
                        """
                        SELECT COUNT(*)
                        FROM audit_logs
                        WHERE tenant_id = :tenant_id
                          AND entity_id = :entity_id
                          AND action = 'recommendation.approved'
                        """
                    ),
                    {
                        "tenant_id": tenant_uuid,
                        "entity_id": str(recommendation_id),
                    },
                ).scalar_one()
                assert persisted is not None
                assert persisted.status == "approved"
                assert persisted.decided_by == owner_uuid
                assert decision_audit_count == 1
        finally:
            allow_session_a_commit.set()

            cleanup_errors: list[str] = []
            worker_stuck = False
            if thread_a_started:
                thread_a.join(timeout=15)
                if thread_a.is_alive():
                    worker_stuck = True
                    cleanup_errors.append("Session A worker could not be stopped.")
            if thread_b_started:
                thread_b.join(timeout=15)
                if thread_b.is_alive():
                    worker_stuck = True
                    cleanup_errors.append("Session B worker could not be stopped.")

            if "a_error" in results:
                cleanup_errors.append(results["a_error"])
            if "b_error" in results:
                cleanup_errors.append(results["b_error"])

            event.remove(
                postgres_engine,
                "after_cursor_execute",
                after_cursor_execute,
            )
            if not worker_stuck:
                if session_a is not None:
                    session_a.close()
                if session_b is not None:
                    session_b.close()
            if cleanup_errors:
                raise RuntimeError(
                    "Concurrent worker cleanup failed: " + "; ".join(cleanup_errors)
                )
    finally:
        allow_session_a_commit.set()
        if tenant_id is not None and not worker_stuck:
            _cleanup_tenant(postgres_engine, tenant_id)
