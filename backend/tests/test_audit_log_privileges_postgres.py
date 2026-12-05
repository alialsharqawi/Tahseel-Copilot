from __future__ import annotations

import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from auth.permissions import Role
from db.models import Customer, Tenant, User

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
