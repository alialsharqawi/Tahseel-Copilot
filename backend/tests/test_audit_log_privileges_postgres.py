from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from auth.dependencies import AuthenticatedUser
from auth.permissions import Role
from auth.security import create_access_token
from db.models import AgentRun, Customer, Recommendation, Tenant, User
from db.session import get_db
from db.tenant_access import TenantContext, TenantScopedDataAccess
from main import app
from services.tasks import TaskService

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = BACKEND_DIR / "alembic.ini"
APP_ROLE = "tahseel_app"
DEFAULT_TEST_PASSWORD = "T050-app-role-test-password"


@pytest.fixture(scope="module")
def privilege_engines() -> tuple[Engine, Engine, str, str]:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run T-050 privilege tests.")

    previous_database_url = os.environ.get("DATABASE_URL")
    previous_app_password = os.environ.get("TAHSEEL_APP_DB_PASSWORD")
    app_password = os.getenv("TAHSEEL_APP_DB_PASSWORD") or DEFAULT_TEST_PASSWORD
    os.environ["DATABASE_URL"] = database_url
    os.environ["TAHSEEL_APP_DB_PASSWORD"] = app_password

    owner_url = make_url(database_url)
    owner_engine = create_engine(database_url)
    app_engine = create_engine(owner_url.set(username=APP_ROLE, password=app_password))
    try:
        with owner_engine.connect() as connection:
            database_name = connection.execute(
                text("SELECT current_database()")
            ).scalar_one()
            owner_role = connection.execute(text("SELECT current_user")).scalar_one()
        if database_name != "tahseel_test":
            pytest.skip(
                "TEST_DATABASE_URL must point to database 'tahseel_test'; "
                f"refused database '{database_name}'."
            )

        command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")
        # The migration normally sets this password. Set it again so the test
        # is deterministic when the database was already at head.
        quoted_password = app_password.replace("'", "''")
        with owner_engine.begin() as connection:
            connection.execute(
                text(f"ALTER ROLE {APP_ROLE} WITH LOGIN PASSWORD '{quoted_password}'")
            )
            connection.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :role"),
                {"role": APP_ROLE},
            ).one()
        yield owner_engine, app_engine, app_password, owner_role
    finally:
        app_engine.dispose()
        owner_engine.dispose()
        if previous_database_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous_database_url
        if previous_app_password is None:
            os.environ.pop("TAHSEEL_APP_DB_PASSWORD", None)
        else:
            os.environ["TAHSEEL_APP_DB_PASSWORD"] = previous_app_password


@pytest.fixture
def identity(privilege_engines: tuple[Engine, Engine, str, str]) -> tuple[UUID, UUID]:
    owner_engine = privilege_engines[0]
    suffix = uuid4().hex
    tenant = Tenant(name=f"T050 Privilege {suffix}", industry="distribution")
    with Session(owner_engine) as session:
        session.add(tenant)
        session.flush()
        user = User(
            tenant_id=tenant.id,
            name="T050 Privilege User",
            email=f"t050-privilege-{suffix}@example.synthetic",
            password_hash="synthetic-test-hash",
            role=Role.OWNER.value,
        )
        session.add(user)
        session.commit()
        tenant_id = tenant.id
        user_id = user.id
    try:
        yield tenant_id, user_id
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM audit_logs WHERE tenant_id = :tenant_id"),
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


def _role_flags(engine: Engine) -> tuple[bool, bool, bool, bool, bool]:
    with engine.connect() as connection:
        return tuple(
            connection.execute(
                text(
                    """
                    SELECT rolsuper, rolbypassrls, rolcreatedb,
                           rolcreaterole, rolcanlogin
                    FROM pg_roles
                    WHERE rolname = :role
                    """
                ),
                {"role": APP_ROLE},
            ).one()
        )


def test_migration_creates_least_privilege_login_role(
    privilege_engines: tuple[Engine, Engine, str, str],
) -> None:
    owner_engine, _app_engine, _password, _owner_role = privilege_engines
    assert _role_flags(owner_engine) == (False, False, False, False, True)

    with owner_engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT has_schema_privilege(:role, 'public', 'CREATE')"),
                {"role": APP_ROLE},
            ).scalar_one()
            is False
        )
        assert (
            connection.execute(
                text(
                    "SELECT has_database_privilege("
                    ":role, current_database(), 'CONNECT')"
                ),
                {"role": APP_ROLE},
            ).scalar_one()
            is True
        )
        assert (
            connection.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = 'public' AND tablename = 'collection_tasks'"
                )
            )
            .scalars()
            .all()
            .count("uq_collection_tasks_tenant_recommendation_pending")
            == 1
        )


def test_audit_table_privileges_are_select_and_insert_only(
    privilege_engines: tuple[Engine, Engine, str, str],
) -> None:
    owner_engine = privilege_engines[0]
    with owner_engine.connect() as connection:
        privileges = connection.execute(
            text(
                """
                SELECT has_table_privilege(:role, 'audit_logs', 'SELECT'),
                       has_table_privilege(:role, 'audit_logs', 'INSERT'),
                       has_table_privilege(:role, 'audit_logs', 'UPDATE'),
                       has_table_privilege(:role, 'audit_logs', 'DELETE'),
                       has_table_privilege(:role, 'audit_logs', 'TRUNCATE'),
                       has_table_privilege(:role, 'audit_logs', 'REFERENCES'),
                       has_table_privilege(:role, 'audit_logs', 'TRIGGER')
                """
            ),
            {"role": APP_ROLE},
        ).one()
    assert tuple(privileges) == (
        True,
        True,
        False,
        False,
        False,
        False,
        False,
    )

    with owner_engine.connect() as connection:
        alembic_privileges = connection.execute(
            text(
                """
                SELECT has_table_privilege(:role, 'alembic_version', 'SELECT'),
                       has_table_privilege(:role, 'alembic_version', 'INSERT'),
                       has_table_privilege(:role, 'alembic_version', 'UPDATE'),
                       has_table_privilege(:role, 'alembic_version', 'DELETE')
                """
            ),
            {"role": APP_ROLE},
        ).one()
    assert tuple(alembic_privileges) == (False, False, False, False)


def test_app_role_can_select_and_insert_audit_rows(
    privilege_engines: tuple[Engine, Engine, str, str],
    identity: tuple[UUID, UUID],
) -> None:
    _owner_engine, app_engine, _password, _owner_role = privilege_engines
    tenant_id, user_id = identity

    with app_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO audit_logs (
                    tenant_id, user_id, action, entity_type, entity_id, before, after
                )
                VALUES (
                    :tenant_id, :user_id, 'synthetic.privilege_test',
                    'synthetic', '1', NULL, NULL
                )
                """
            ),
            {"tenant_id": tenant_id, "user_id": user_id},
        )
        count = connection.execute(
            text(
                "SELECT count(*) FROM audit_logs "
                "WHERE tenant_id = :tenant_id "
                "AND action = 'synthetic.privilege_test'"
            ),
            {"tenant_id": tenant_id},
        ).scalar_one()
    assert count == 1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE audit_logs SET action = 'tampered'",
        "DELETE FROM audit_logs",
        "TRUNCATE audit_logs",
        "ALTER TABLE audit_logs ADD COLUMN tampered BOOLEAN",
        "DROP TABLE audit_logs",
    ],
)
def test_app_role_cannot_mutate_or_own_audit_history(
    privilege_engines: tuple[Engine, Engine, str, str],
    statement: str,
) -> None:
    _owner_engine, app_engine, _password, _owner_role = privilege_engines
    with pytest.raises(DBAPIError):
        with app_engine.begin() as connection:
            connection.exec_driver_sql(statement)


def test_app_role_cannot_upsert_audit_history_with_on_conflict_do_update(
    privilege_engines: tuple[Engine, Engine, str, str],
    identity: tuple[UUID, UUID],
) -> None:
    _owner_engine, app_engine, _password, _owner_role = privilege_engines
    tenant_id, user_id = identity
    audit_id = uuid4()

    with app_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO audit_logs (
                    id, tenant_id, user_id, action, entity_type, entity_id, before, after
                )
                VALUES (
                    :id, :tenant_id, :user_id, 'synthetic.privilege_test',
                    'synthetic', '1', NULL, NULL
                )
                """
            ),
            {"id": audit_id, "tenant_id": tenant_id, "user_id": user_id},
        )

    with pytest.raises(DBAPIError):
        with app_engine.begin() as connection:
            connection.execute(
                text(
                    """
                    INSERT INTO audit_logs (
                        id, tenant_id, user_id, action, entity_type, entity_id, before, after
                    )
                    VALUES (
                        :id, :tenant_id, :user_id, 'synthetic.privilege_test',
                        'synthetic', '1', NULL, NULL
                    )
                    ON CONFLICT (id) DO UPDATE SET action = 'tampered'
                    """
                ),
                {"id": audit_id, "tenant_id": tenant_id, "user_id": user_id},
            )


def test_app_role_cannot_escalate_to_the_database_owner(
    privilege_engines: tuple[Engine, Engine, str, str],
) -> None:
    _owner_engine, app_engine, _password, owner_role = privilege_engines
    with pytest.raises(DBAPIError):
        with app_engine.begin() as connection:
            connection.exec_driver_sql(f'SET ROLE "{owner_role}"')


def test_app_role_can_still_write_normal_business_tables(
    privilege_engines: tuple[Engine, Engine, str, str],
    identity: tuple[UUID, UUID],
) -> None:
    owner_engine, app_engine, _password, _owner_role = privilege_engines
    tenant_id, _user_id = identity
    customer = Customer(
        tenant_id=tenant_id,
        name="T050 Writable Customer",
        payment_terms="Net 30",
        tier="regular",
        status="active",
    )
    with Session(owner_engine) as session:
        session.add(customer)
        session.commit()
        customer_id = customer.id

    try:
        with app_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE customers SET contact_person = :contact "
                    "WHERE id = :customer_id"
                ),
                {"contact": "Runtime write", "customer_id": customer_id},
            )
        with owner_engine.connect() as connection:
            value = connection.execute(
                text("SELECT contact_person FROM customers WHERE id = :id"),
                {"id": customer_id},
            ).scalar_one()
        assert value == "Runtime write"
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM customers WHERE id = :customer_id"),
                {"customer_id": customer_id},
            )


def test_app_role_executes_task_service_for_update_and_audit_logs_api(
    privilege_engines: tuple[Engine, Engine, str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner_engine, app_engine, _password, _owner_role = privilege_engines
    monkeypatch.setenv(
        "APP_SECRET_KEY",
        "t050-app-role-runtime-test-secret-key-32-bytes",
    )
    suffix = uuid4().hex
    with Session(owner_engine) as session:
        tenant = Tenant(
            name=f"T050 App Runtime {suffix}",
            industry="distribution",
        )
        session.add(tenant)
        session.flush()
        owner = User(
            tenant_id=tenant.id,
            name="Runtime Owner",
            email=f"runtime-owner-{suffix}@example.synthetic",
            password_hash="synthetic-test-hash",
            role=Role.OWNER.value,
        )
        collector = User(
            tenant_id=tenant.id,
            name="Runtime Collector",
            email=f"runtime-collector-{suffix}@example.synthetic",
            password_hash="synthetic-test-hash",
            role=Role.COLLECTOR.value,
        )
        session.add_all([owner, collector])
        session.flush()
        customer = Customer(
            tenant_id=tenant.id,
            name="Runtime Customer",
            payment_terms="Net 30",
            tier="regular",
            assigned_collector=collector.id,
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
        recommendation = Recommendation(
            tenant_id=tenant.id,
            customer_id=customer.id,
            agent_run_id=run.id,
            action="CALL",
            reasons=["synthetic reason"],
            citations=["synthetic citation"],
            requires_manager_review=False,
            status="approved",
            decided_by=owner.id,
            decided_at=datetime.now(timezone.utc),
            decision_reason="Synthetic approval",
        )
        session.add(recommendation)
        session.commit()
        tenant_id = tenant.id
        owner_id = owner.id
        owner_email = owner.email
        recommendation_id = recommendation.id

    owner_actor = AuthenticatedUser(
        id=owner_id,
        tenant_id=tenant_id,
        name="Runtime Owner",
        email=owner_email,
        role=Role.OWNER,
    )

    try:
        with Session(app_engine) as app_session:
            current_role = app_session.execute(text("SELECT current_user")).scalar_one()
            assert current_role == APP_ROLE
            access = TenantScopedDataAccess(app_session, TenantContext(tenant_id))
            service = TaskService(access, app_session)
            created = service.create_task(
                current_user=owner_actor,
                recommendation_id=recommendation_id,
                due_at=datetime.now(timezone.utc) + timedelta(days=3),
                notes="Created under tahseel_app",
            )
            app_session.commit()

            updated = service.update_task(
                current_user=owner_actor,
                task_id=created.id,
                updates={"status": "done", "notes": "Completed under tahseel_app"},
            )
            app_session.commit()
            assert updated.status == "done"

        token, _ = create_access_token(
            user_id=owner_id,
            tenant_id=tenant_id,
            role=Role.OWNER,
        )

        def override_app_db():
            with Session(app_engine) as session:
                yield session

        app.dependency_overrides[get_db] = override_app_db
        try:
            with TestClient(app) as client:
                response = client.get(
                    "/api/v1/audit-logs?entity_type=task&limit=10",
                    headers={"Authorization": f"Bearer {token}"},
                )
        finally:
            app.dependency_overrides.clear()

        assert response.status_code == 200, response.text
        rows = response.json()
        assert [row["action"] for row in rows] == ["task.updated", "task.created"]
        assert all(row["user_name"] == "Runtime Owner" for row in rows)
        assert all(row["entity_id"] == str(created.id) for row in rows)
    finally:
        with owner_engine.begin() as connection:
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
