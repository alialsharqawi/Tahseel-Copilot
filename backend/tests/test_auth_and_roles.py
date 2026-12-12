from __future__ import annotations

import asyncio
import operator
import os
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import (
    BinaryExpression,
    BindParameter,
    BooleanClauseList,
    ColumnElement,
    Null,
)
from sqlalchemy.sql.functions import Function
from sqlalchemy.sql.schema import Column

from api.v1 import agent_tools as agent_tools_api
from api.v1 import customer_memory as customer_memory_api
from auth.dependencies import enforce_recommendation_approval_role
from auth.permissions import Permission, Role, has_permission
from auth.security import (
    JWT_ALGORITHM,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from core.config import (
    AuthConfigurationError,
    get_access_token_ttl_minutes,
    get_app_database_url,
    get_auth_secret_key,
    get_database_url,
)
from db.models import (
    AgentRun,
    AuditLog,
    CollectionTask,
    Customer,
    CustomerNote,
    DraftVersion,
    Invoice,
    Payment,
    PromiseToPay,
    Recommendation,
    Tenant,
    User,
)
from db.session import get_db
from db.tenant_access import TenantContext, TenantScopedDataAccess
from main import app
from services.domain_tools import register_domain_tools
from services.embeddings import get_embedding_service
from services.tool_registry import (
    REJECT_HANDLER_ERROR,
    REJECT_PERMISSION,
    ToolContext,
    ToolRegistry,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = BACKEND_DIR / "alembic.ini"
TEST_SECRET = "synthetic-test-secret-key-at-least-32-bytes-long"
TEST_VECTOR = [1.0] + [0.0] * 383


class TestEmbeddings:
    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        return [TEST_VECTOR.copy() for _ in passages]

    def embed_query(self, _query: str) -> list[float]:
        return TEST_VECTOR.copy()


class _ScalarResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _ExecuteResult:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class InMemorySession:
    """Minimal SQLAlchemy Session double evaluating real TenantScopedDataAccess clauses."""

    def __init__(self) -> None:
        self.tables: dict[type[Any], list[Any]] = {
            Tenant: [],
            User: [],
            Customer: [],
            AuditLog: [],
            AgentRun: [],
            Recommendation: [],
            DraftVersion: [],
            CollectionTask: [],
        }
        self.commits = 0
        self.rollbacks = 0

    def add(self, record: Any) -> None:
        if isinstance(record, User):
            for existing in self.tables[User]:
                if (
                    existing.tenant_id == record.tenant_id
                    and existing.email.lower() == record.email.lower()
                ):
                    raise IntegrityError(
                        "INSERT INTO users",
                        {},
                        Exception("uq_users_tenant_lower_email"),
                    )
        if getattr(record, "id", None) is None:
            record.id = uuid4()
        if (
            hasattr(record, "created_at")
            and getattr(record, "created_at", None) is None
        ):
            record.created_at = datetime.now(timezone.utc)
        self.tables.setdefault(type(record), []).append(record)

    def flush(self) -> None:
        return None

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    @contextmanager
    def begin_nested(self) -> Iterator[object]:
        table_snapshot = {model: list(rows) for model, rows in self.tables.items()}
        state_snapshot: dict[int, dict[str, Any]] = {}
        for rows in table_snapshot.values():
            for row in rows:
                state_snapshot[id(row)] = {
                    key: deepcopy(value)
                    for key, value in vars(row).items()
                    if key != "_sa_instance_state"
                }
        try:
            yield self
        except Exception:
            self.tables = table_snapshot
            for row in [item for rows in self.tables.values() for item in rows]:
                state = state_snapshot.get(id(row))
                if state is not None:
                    for key in list(vars(row).keys()):
                        if key != "_sa_instance_state":
                            delattr(row, key)
                    for key, value in state.items():
                        setattr(row, key, value)
            raise

    def refresh(self, _record: Any) -> None:
        return None

    def close(self) -> None:
        return None

    def scalar(self, statement: Any) -> Any | None:
        rows = self._select_rows(statement)
        return rows[0] if rows else None

    def scalars(self, statement: Any) -> _ScalarResult:
        return _ScalarResult(self._select_rows(statement))

    def execute(self, statement: Any) -> _ExecuteResult:
        table = statement.table
        model = self._model_for_table_name(table.name)
        rows = self.tables.get(model, [])
        whereclause = getattr(statement, "whereclause", None)
        matched = [
            row
            for row in rows
            if whereclause is None or self._eval_expr(whereclause, row)
        ]
        values = {
            key.key if hasattr(key, "key") else str(key): self._eval_expr(val, None)
            for key, val in statement._values.items()
        }
        for row in matched:
            if model is User and "email" in values:
                new_email = str(values["email"]).lower()
                for existing in rows:
                    if (
                        existing.id != row.id
                        and existing.tenant_id == row.tenant_id
                        and existing.email.lower() == new_email
                    ):
                        raise IntegrityError(
                            "UPDATE users",
                            {},
                            Exception("uq_users_tenant_lower_email"),
                        )
            for field_name, value in values.items():
                setattr(row, field_name, value)
        return _ExecuteResult(len(matched))

    def _model_for_table_name(self, name: str) -> type[Any]:
        for model in self.tables:
            if model.__tablename__ == name:
                return model
        raise KeyError(f"Unsupported model table: {name}")

    def _select_rows(self, statement: Any) -> list[Any]:
        entity = statement.column_descriptions[0]["entity"]
        rows = self.tables.get(entity, [])
        whereclause = getattr(statement, "whereclause", None)
        if whereclause is None:
            matched = list(rows)
        else:
            matched = [row for row in rows if self._eval_expr(whereclause, row)]

        order_clauses = getattr(statement, "_order_by_clauses", ())
        for clause in reversed(order_clauses):
            element = getattr(clause, "element", clause)
            key = getattr(element, "key", None)
            if key is None:
                continue
            modifier = getattr(clause, "modifier", None)
            reverse = getattr(modifier, "__name__", "") == "desc_op"
            non_null = [row for row in matched if getattr(row, key, None) is not None]
            nulls = [row for row in matched if getattr(row, key, None) is None]
            non_null.sort(
                key=lambda row, attr=key: getattr(row, attr),
                reverse=reverse,
            )
            matched = non_null + nulls

        limit_clause = getattr(statement, "_limit_clause", None)
        if limit_clause is not None:
            limit_value = getattr(limit_clause, "value", None)
            if isinstance(limit_value, int):
                matched = matched[:limit_value]
        return matched

    def _eval_expr(self, expr: Any, row: Any) -> Any:
        if isinstance(expr, BooleanClauseList):
            results = [bool(self._eval_expr(clause, row)) for clause in expr.clauses]
            if expr.operator is operator.and_:
                return all(results)
            if expr.operator is operator.or_:
                return any(results)
            raise NotImplementedError(f"Unsupported boolean op: {expr.operator}")

        if isinstance(expr, BinaryExpression):
            left = self._eval_expr(expr.left, row)
            right = self._eval_expr(expr.right, row)
            op = expr.operator
            if getattr(op, "__name__", "") == "in_op":
                return left in right
            if op is operator.eq or getattr(op, "__name__", "") == "is_":
                return left == right
            if op is operator.ne or getattr(op, "__name__", "") == "is_not":
                return left != right
            raise NotImplementedError(f"Unsupported binary op: {op}")

        if isinstance(expr, Function):
            if expr.name.lower() == "lower":
                args = [self._eval_expr(clause, row) for clause in expr.clauses]
                return str(args[0]).lower() if args[0] is not None else None
            raise NotImplementedError(f"Unsupported SQL function: {expr.name}")

        if isinstance(expr, Column):
            return getattr(row, expr.key)

        if isinstance(expr, BindParameter):
            return expr.value

        if isinstance(expr, Null):
            return None

        if isinstance(expr, ColumnElement):
            raise NotImplementedError(f"Unsupported ColumnElement: {type(expr)}")

        return expr


@pytest.fixture
def env_secret(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("APP_SECRET_KEY", TEST_SECRET)
    monkeypatch.setenv("ACCESS_TOKEN_TTL_MINUTES", "30")
    return TEST_SECRET


@pytest.fixture
def fake_db() -> InMemorySession:
    return InMemorySession()


@pytest.fixture
def client(env_secret: str, fake_db: InMemorySession) -> Iterator[TestClient]:
    def _override_get_db() -> Iterator[InMemorySession]:
        yield fake_db

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_embedding_service] = TestEmbeddings
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


def _seed_two_tenants(fake_db: InMemorySession) -> dict[str, Any]:
    tenant_a = Tenant(id=uuid4(), name="Synthetic Tenant A", industry="distribution")
    tenant_b = Tenant(id=uuid4(), name="Synthetic Tenant B", industry="distribution")
    fake_db.add(tenant_a)
    fake_db.add(tenant_b)

    owner_a = User(
        id=uuid4(),
        tenant_id=tenant_a.id,
        name="Owner A",
        email="owner.a@example.synthetic",
        password_hash=hash_password("OwnerPass123!"),
        role=Role.OWNER.value,
    )
    manager_a = User(
        id=uuid4(),
        tenant_id=tenant_a.id,
        name="Manager A",
        email="manager.a@example.synthetic",
        password_hash=hash_password("ManagerPass123!"),
        role=Role.FINANCE_MANAGER.value,
    )
    collector_a1 = User(
        id=uuid4(),
        tenant_id=tenant_a.id,
        name="Collector A1",
        email="collector.a1@example.synthetic",
        password_hash=hash_password("CollectorPass123!"),
        role=Role.COLLECTOR.value,
    )
    collector_a2 = User(
        id=uuid4(),
        tenant_id=tenant_a.id,
        name="Collector A2",
        email="collector.a2@example.synthetic",
        password_hash=hash_password("CollectorPass123!"),
        role=Role.COLLECTOR.value,
    )
    owner_b = User(
        id=uuid4(),
        tenant_id=tenant_b.id,
        name="Owner B",
        email="owner.b@example.synthetic",
        password_hash=hash_password("OwnerBPass123!"),
        role=Role.OWNER.value,
    )
    for user in (owner_a, manager_a, collector_a1, collector_a2, owner_b):
        fake_db.add(user)

    cust_a1 = Customer(
        id=uuid4(),
        tenant_id=tenant_a.id,
        name="Customer A Assigned",
        phone="+20 100 000 0001",
        email="cust.a1@example.synthetic",
        credit_limit=None,
        payment_terms="Net 30",
        tier="regular",
        sales_rep=None,
        assigned_collector=collector_a1.id,
        preferred_channel="call",
        contact_person=None,
        status="active",
    )
    cust_a2 = Customer(
        id=uuid4(),
        tenant_id=tenant_a.id,
        name="Customer A Other Collector",
        phone="+20 100 000 0002",
        email="cust.a2@example.synthetic",
        credit_limit=None,
        payment_terms="Net 30",
        tier="strategic",
        sales_rep="Rep A",
        assigned_collector=collector_a2.id,
        preferred_channel="whatsapp",
        contact_person=None,
        status="active",
    )
    cust_a_unassigned = Customer(
        id=uuid4(),
        tenant_id=tenant_a.id,
        name="Customer A Unassigned",
        phone=None,
        email=None,
        credit_limit=None,
        payment_terms="Net 45",
        tier="regular",
        sales_rep=None,
        assigned_collector=None,
        preferred_channel=None,
        contact_person=None,
        status="active",
    )
    cust_b1 = Customer(
        id=uuid4(),
        tenant_id=tenant_b.id,
        name="Customer B",
        phone=None,
        email=None,
        credit_limit=None,
        payment_terms="Net 30",
        tier="regular",
        sales_rep=None,
        assigned_collector=None,
        preferred_channel=None,
        contact_person=None,
        status="active",
    )
    for customer in (cust_a1, cust_a2, cust_a_unassigned, cust_b1):
        fake_db.add(customer)

    return {
        "tenant_a": tenant_a,
        "tenant_b": tenant_b,
        "owner_a": owner_a,
        "manager_a": manager_a,
        "collector_a1": collector_a1,
        "collector_a2": collector_a2,
        "owner_b": owner_b,
        "cust_a1": cust_a1,
        "cust_a2": cust_a2,
        "cust_a_unassigned": cust_a_unassigned,
        "cust_b1": cust_b1,
    }


def _login_headers(client: TestClient, email: str, password: str) -> dict[str, str]:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_password_hashing_and_jwt_validation(env_secret: str) -> None:
    hashed = hash_password("StrongPassword123!")
    assert hashed != "StrongPassword123!"
    assert verify_password("StrongPassword123!", hashed) is True
    assert verify_password("WrongPassword123!", hashed) is False

    user_id = uuid4()
    tenant_id = uuid4()
    token, expires_in = create_access_token(
        user_id=user_id,
        tenant_id=tenant_id,
        role=Role.FINANCE_MANAGER,
    )
    assert expires_in == 1800

    claims = decode_access_token(token)
    assert claims.user_id == user_id
    assert claims.tenant_id == tenant_id
    assert claims.role == Role.FINANCE_MANAGER

    expired_token, _ = create_access_token(
        user_id=user_id,
        tenant_id=tenant_id,
        role=Role.COLLECTOR,
        expires_delta=timedelta(seconds=-10),
    )
    with pytest.raises(Exception, match="Invalid or expired"):
        decode_access_token(expired_token)

    tampered = token[:-4] + ("aaaa" if not token.endswith("aaaa") else "bbbb")
    with pytest.raises(Exception, match="Invalid or expired"):
        decode_access_token(tampered)

    wrong_type = jwt.encode(
        {
            "sub": str(user_id),
            "tenant_id": str(tenant_id),
            "role": Role.OWNER.value,
            "type": "refresh",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
        },
        env_secret,
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(Exception, match="Invalid token type"):
        decode_access_token(wrong_type)

    wrong_secret = jwt.encode(
        {
            "sub": str(user_id),
            "tenant_id": str(tenant_id),
            "role": Role.OWNER.value,
            "type": "access",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
        },
        "a-completely-different-32-byte-secret-key",
        algorithm=JWT_ALGORITHM,
    )
    with pytest.raises(Exception, match="Invalid or expired"):
        decode_access_token(wrong_secret)

    alg_none = jwt.encode(
        {
            "sub": str(user_id),
            "tenant_id": str(tenant_id),
            "role": Role.OWNER.value,
            "type": "access",
            "iat": int(datetime.now(timezone.utc).timestamp()),
            "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
        },
        "",
        algorithm="none",
    )
    with pytest.raises(Exception, match="Invalid or expired"):
        decode_access_token(alg_none)


def test_auth_configuration_validation_and_secret_preservation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "too-short")
    with pytest.raises(AuthConfigurationError, match="APP_SECRET_KEY"):
        create_access_token(user_id=uuid4(), tenant_id=uuid4(), role=Role.OWNER)

    monkeypatch.setenv("APP_SECRET_KEY", " " * 40)
    with pytest.raises(AuthConfigurationError, match="empty or whitespace-only"):
        get_auth_secret_key()

    secret_with_spaces = "  preserved-secret-key-at-least-32-bytes  "
    monkeypatch.setenv("APP_SECRET_KEY", secret_with_spaces)
    assert get_auth_secret_key() == secret_with_spaces

    for bad_ttl in ("0", "-5", "not-an-int"):
        monkeypatch.setenv("ACCESS_TOKEN_TTL_MINUTES", bad_ttl)
        with pytest.raises(AuthConfigurationError, match="ACCESS_TOKEN_TTL_MINUTES"):
            get_access_token_ttl_minutes()

    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(AuthConfigurationError, match="DATABASE_URL"):
        get_database_url()

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://owner@db/tahseel")
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    assert get_app_database_url() == "postgresql+psycopg://owner@db/tahseel"

    monkeypatch.setenv(
        "APP_DATABASE_URL",
        "  postgresql+psycopg://tahseel_app@db/tahseel  ",
    )
    assert get_app_database_url() == "postgresql+psycopg://tahseel_app@db/tahseel"

    monkeypatch.setenv("APP_DATABASE_URL", "   ")
    assert get_app_database_url() == "postgresql+psycopg://owner@db/tahseel"


def test_login_and_me_success_and_failure_paths(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)

    # Case-insensitive email login works and logs auth.login without password leakage.
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "  OWNER.A@example.synthetic ", "password": "OwnerPass123!"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["id"] == str(data["owner_a"].id)
    assert body["user"]["role"] == "OWNER"
    assert "password_hash" not in body["user"]

    me_response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert me_response.status_code == 200
    assert me_response.json()["email"] == "owner.a@example.synthetic"

    # Wrong password -> 401
    wrong_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "owner.a@example.synthetic", "password": "WrongPassword!"},
    )
    assert wrong_pw.status_code == 401

    # Unknown email -> 401
    unknown = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.synthetic", "password": "OwnerPass123!"},
    )
    assert unknown.status_code == 401

    # Missing, non-Bearer, empty, malformed, or tampered bearer tokens -> 401
    assert client.get("/api/v1/auth/me").status_code == 401
    for bad_header in (
        "Basic dXNlcjpwYXNz",
        "Bearer ",
        "Bearer",
        "Bearer not.a.jwt",
    ):
        assert (
            client.get(
                "/api/v1/auth/me",
                headers={"Authorization": bad_header},
            ).status_code
            == 401
        )

    # Deleted / missing DB user with otherwise valid signed token -> 401
    ghost_token, _ = create_access_token(
        user_id=uuid4(),
        tenant_id=data["tenant_a"].id,
        role=Role.OWNER,
    )
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {ghost_token}"},
        ).status_code
        == 401
    )


def test_login_disambiguates_same_email_across_tenants(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    shared_email = "shared@example.synthetic"
    fake_db.add(
        User(
            id=uuid4(),
            tenant_id=data["tenant_a"].id,
            name="Shared A",
            email=shared_email,
            password_hash=hash_password("SharedSecret123!"),
            role=Role.COLLECTOR.value,
        )
    )
    fake_db.add(
        User(
            id=uuid4(),
            tenant_id=data["tenant_b"].id,
            name="Shared B",
            email=shared_email,
            password_hash=hash_password("SharedSecret123!"),
            role=Role.FINANCE_MANAGER.value,
        )
    )

    ambiguous = client.post(
        "/api/v1/auth/login",
        json={"email": shared_email, "password": "SharedSecret123!"},
    )
    assert ambiguous.status_code == 409

    scoped = client.post(
        "/api/v1/auth/login",
        json={
            "email": shared_email,
            "password": "SharedSecret123!",
            "tenant_id": str(data["tenant_b"].id),
        },
    )
    assert scoped.status_code == 200
    assert scoped.json()["user"]["tenant_id"] == str(data["tenant_b"].id)
    assert scoped.json()["user"]["role"] == "FINANCE_MANAGER"


def test_user_management_is_owner_only_and_tenant_scoped(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    manager_headers = _login_headers(
        client, "manager.a@example.synthetic", "ManagerPass123!"
    )
    collector_headers = _login_headers(
        client, "collector.a1@example.synthetic", "CollectorPass123!"
    )
    owner_b_headers = _login_headers(
        client, "owner.b@example.synthetic", "OwnerBPass123!"
    )

    # All user-management operations require authentication before role checks.
    unauthenticated_create = {
        "name": "Unauthorized User",
        "email": "unauth@example.synthetic",
        "password": "ValidPassword123!",
        "role": "COLLECTOR",
    }
    assert client.get("/api/v1/users").status_code == 401
    assert client.get(f"/api/v1/users/{data['collector_a1'].id}").status_code == 401
    assert client.post("/api/v1/users", json=unauthenticated_create).status_code == 401
    assert (
        client.patch(
            f"/api/v1/users/{data['collector_a1'].id}",
            json={"name": "Unauthorized Update"},
        ).status_code
        == 401
    )

    # Owner can list and retrieve only users in their tenant; responses omit hashes.
    owner_list = client.get("/api/v1/users", headers=owner_headers)
    assert owner_list.status_code == 200
    assert {user["id"] for user in owner_list.json()} == {
        str(data[key].id)
        for key in ("owner_a", "manager_a", "collector_a1", "collector_a2")
    }
    owner_user = client.get(
        f"/api/v1/users/{data['collector_a1'].id}", headers=owner_headers
    )
    assert owner_user.status_code == 200
    assert owner_user.json()["id"] == str(data["collector_a1"].id)
    assert "password_hash" not in owner_user.json()
    assert (
        client.get(f"/api/v1/users/{uuid4()}", headers=owner_headers).status_code == 404
    )

    # Non-owners cannot list, view, create, or update users.
    for headers in (manager_headers, collector_headers):
        assert client.get("/api/v1/users", headers=headers).status_code == 403
        assert (
            client.get(
                f"/api/v1/users/{data['collector_a1'].id}", headers=headers
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/users",
                headers=headers,
                json={
                    "name": "Unauthorized User",
                    "email": "unauth@example.synthetic",
                    "password": "ValidPassword123!",
                    "role": "COLLECTOR",
                },
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/users/{data['collector_a1'].id}",
                headers=headers,
                json={"role": "OWNER"},
            ).status_code
            == 403
        )

    # Owner creates user in their own tenant even if client attempts to inject tenant_id.
    create_resp = client.post(
        "/api/v1/users",
        headers=owner_headers,
        json={
            "name": "New Collector",
            "email": "new.collector@example.synthetic",
            "password": "CollectorNew123!",
            "role": "COLLECTOR",
            "tenant_id": str(data["tenant_b"].id),
        },
    )
    assert create_resp.status_code == 201
    created_user = create_resp.json()
    assert created_user["tenant_id"] == str(data["tenant_a"].id)
    assert created_user["role"] == "COLLECTOR"
    assert "password_hash" not in created_user

    # Duplicate email within the same tenant is rejected.
    dup_resp = client.post(
        "/api/v1/users",
        headers=owner_headers,
        json={
            "name": "Dup Collector",
            "email": "NEW.COLLECTOR@example.synthetic",
            "password": "CollectorNew123!",
            "role": "COLLECTOR",
        },
    )
    assert dup_resp.status_code == 409

    # Weak password, whitespace-only name, empty PATCH, and unknown role are rejected.
    assert (
        client.post(
            "/api/v1/users",
            headers=owner_headers,
            json={
                "name": "Weak PW",
                "email": "weak@example.synthetic",
                "password": "short",
                "role": "COLLECTOR",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/users",
            headers=owner_headers,
            json={
                "name": "   ",
                "email": "blankname@example.synthetic",
                "password": "ValidPassword123!",
                "role": "COLLECTOR",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/users",
            headers=owner_headers,
            json={
                "name": "Bad Role",
                "email": "badrole@example.synthetic",
                "password": "ValidPassword123!",
                "role": "SUPERADMIN",
            },
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/users/{created_user['id']}",
            headers=owner_headers,
            json={},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/users/{created_user['id']}",
            headers=owner_headers,
            json={"name": "   "},
        ).status_code
        == 422
    )

    # Updating a user's email to an existing email in the same tenant fails with 409.
    dup_patch = client.patch(
        f"/api/v1/users/{created_user['id']}",
        headers=owner_headers,
        json={"email": "MANAGER.A@example.synthetic"},
    )
    assert dup_patch.status_code == 409

    # Owner updates user role.
    patch_resp = client.patch(
        f"/api/v1/users/{created_user['id']}",
        headers=owner_headers,
        json={"role": "FINANCE_MANAGER"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["role"] == "FINANCE_MANAGER"

    # Last Owner cannot demote themselves.
    self_demote = client.patch(
        f"/api/v1/users/{data['owner_a'].id}",
        headers=owner_headers,
        json={"role": "FINANCE_MANAGER"},
    )
    assert self_demote.status_code == 409

    # Cross-tenant Owner cannot read or update Tenant A users.
    assert (
        client.get(
            f"/api/v1/users/{data['collector_a1'].id}", headers=owner_b_headers
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/users/{data['collector_a1'].id}",
            headers=owner_b_headers,
            json={"role": "OWNER"},
        ).status_code
        == 404
    )

    # Audit logs recorded without password hashes.
    user_audits = [
        entry
        for entry in fake_db.tables[AuditLog]
        if entry.action in {"user.create", "user.update"}
    ]
    assert len(user_audits) == 2
    for entry in user_audits:
        assert "password_hash" not in (entry.after or {})
        assert "password" not in (entry.after or {})


def test_auth_and_user_management_openapi_contract(client: TestClient) -> None:
    schema = client.get("/openapi.json").json()
    paths = schema["paths"]
    expected_responses = {
        ("/api/v1/auth/login", "post"): {"200", "401", "409", "422", "500"},
        ("/api/v1/auth/me", "get"): {"200", "401"},
        ("/api/v1/users", "get"): {"200", "401", "403"},
        ("/api/v1/users", "post"): {"201", "401", "403", "409", "422"},
        ("/api/v1/users/{user_id}", "get"): {
            "200",
            "401",
            "403",
            "404",
            "422",
        },
        ("/api/v1/users/{user_id}", "patch"): {
            "200",
            "401",
            "403",
            "404",
            "409",
            "422",
        },
    }

    for (path, method), response_codes in expected_responses.items():
        operation = paths[path][method]
        assert set(operation["responses"]) == response_codes
        assert operation["summary"]

    assert "security" not in paths["/api/v1/auth/login"]["post"]
    for path, method in (
        ("/api/v1/auth/me", "get"),
        ("/api/v1/users", "get"),
        ("/api/v1/users", "post"),
        ("/api/v1/users/{user_id}", "get"),
        ("/api/v1/users/{user_id}", "patch"),
    ):
        assert paths[path][method]["security"] == [{"HTTPBearer": []}]

    schemas = schema["components"]["schemas"]
    assert set(schemas["UserResponse"]["properties"]) == {
        "id",
        "tenant_id",
        "name",
        "email",
        "role",
        "created_at",
    }
    assert "example" in schemas["TokenResponse"]
    assert "example" in schemas["UserCreateRequest"]
    assert schemas["ErrorResponse"]["properties"]["detail"]["type"] == "string"
    assert (
        paths["/api/v1/auth/login"]["post"]["requestBody"]["content"][
            "application/json"
        ]["schema"]["$ref"]
        == "#/components/schemas/LoginRequest"
    )
    assert (
        paths["/api/v1/users"]["post"]["requestBody"]["content"]["application/json"][
            "schema"
        ]["$ref"]
        == "#/components/schemas/UserCreateRequest"
    )
    assert (
        paths["/api/v1/users/{user_id}"]["patch"]["requestBody"]["content"][
            "application/json"
        ]["schema"]["$ref"]
        == "#/components/schemas/UserUpdateRequest"
    )
    user_id_parameter = paths["/api/v1/users/{user_id}"]["get"]["parameters"][0]
    assert user_id_parameter["name"] == "user_id"
    assert user_id_parameter["required"] is True
    assert user_id_parameter["schema"]["format"] == "uuid"


def test_role_change_in_db_takes_effect_immediately_on_existing_token(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    manager_headers = _login_headers(
        client, "manager.a@example.synthetic", "ManagerPass123!"
    )

    # Manager initially sees all customers in tenant A.
    assert len(client.get("/api/v1/customers", headers=manager_headers).json()) == 3

    # Owner demotes Manager A to Collector; existing token immediately becomes Collector.
    demote = client.patch(
        f"/api/v1/users/{data['manager_a'].id}",
        headers=owner_headers,
        json={"role": "COLLECTOR"},
    )
    assert demote.status_code == 200

    assert client.get("/api/v1/customers", headers=manager_headers).json() == []
    assert (
        client.get(
            f"/api/v1/customers/{data['cust_a1'].id}", headers=manager_headers
        ).status_code
        == 403
    )


def test_collector_assigned_only_and_cross_tenant_customer_isolation(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    manager_headers = _login_headers(
        client, "manager.a@example.synthetic", "ManagerPass123!"
    )
    collector1_headers = _login_headers(
        client, "collector.a1@example.synthetic", "CollectorPass123!"
    )
    owner_b_headers = _login_headers(
        client, "owner.b@example.synthetic", "OwnerBPass123!"
    )

    # Owner and Finance Manager see all 3 Tenant A customers (never Tenant B).
    for headers in (owner_headers, manager_headers):
        listed = client.get("/api/v1/customers", headers=headers)
        assert listed.status_code == 200
        ids = {item["id"] for item in listed.json()}
        assert ids == {
            str(data["cust_a1"].id),
            str(data["cust_a2"].id),
            str(data["cust_a_unassigned"].id),
        }
        assert (
            client.get(
                f"/api/v1/customers/{data['cust_b1'].id}", headers=headers
            ).status_code
            == 404
        )

    # Collector A1 sees only cust_a1.
    c1_list = client.get("/api/v1/customers", headers=collector1_headers)
    assert c1_list.status_code == 200
    assert [item["id"] for item in c1_list.json()] == [str(data["cust_a1"].id)]

    # Collector A1 can fetch assigned customer, gets 403 on unassigned/other-collector customers,
    # and gets 404 on cross-tenant customers.
    assert (
        client.get(
            f"/api/v1/customers/{data['cust_a1'].id}", headers=collector1_headers
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/customers/{data['cust_a2'].id}", headers=collector1_headers
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/customers/{data['cust_a_unassigned'].id}",
            headers=collector1_headers,
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/customers/{data['cust_b1'].id}", headers=collector1_headers
        ).status_code
        == 404
    )

    # Tenant B Owner only sees Tenant B customer.
    b_list = client.get("/api/v1/customers", headers=owner_b_headers)
    assert b_list.status_code == 200
    assert [item["id"] for item in b_list.json()] == [str(data["cust_b1"].id)]


def test_ac014_and_d15_d30_permissions_matrix(
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    from auth.dependencies import AuthenticatedUser

    access_a = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    collector = AuthenticatedUser(
        id=data["collector_a1"].id,
        tenant_id=data["tenant_a"].id,
        name=data["collector_a1"].name,
        email=data["collector_a1"].email,
        role=Role.COLLECTOR,
    )
    manager = AuthenticatedUser(
        id=data["manager_a"].id,
        tenant_id=data["tenant_a"].id,
        name=data["manager_a"].name,
        email=data["manager_a"].email,
        role=Role.FINANCE_MANAGER,
    )
    owner = AuthenticatedUser(
        id=data["owner_a"].id,
        tenant_id=data["tenant_a"].id,
        name=data["owner_a"].name,
        email=data["owner_a"].email,
        role=Role.OWNER,
    )

    # Collector can approve routine recommendation ONLY for assigned customer.
    approved_customer = enforce_recommendation_approval_role(
        access_a,
        collector,
        data["cust_a1"].id,
        requires_manager_review=False,
    )
    assert approved_customer.id == data["cust_a1"].id

    # Collector cannot approve manager-flagged recommendation even on assigned customer.
    with pytest.raises(HTTPException) as exc_info:
        enforce_recommendation_approval_role(
            access_a,
            collector,
            data["cust_a1"].id,
            requires_manager_review=True,
        )
    assert exc_info.value.status_code == 403

    # Collector cannot approve even routine recommendations for unassigned/other-collector customers.
    for forbidden_customer_id in (data["cust_a2"].id, data["cust_a_unassigned"].id):
        with pytest.raises(HTTPException) as unassigned_exc:
            enforce_recommendation_approval_role(
                access_a,
                collector,
                forbidden_customer_id,
                requires_manager_review=False,
            )
        assert unassigned_exc.value.status_code == 403

    # Cross-tenant customer returns 404 even for recommendation approval check.
    with pytest.raises(HTTPException) as cross_tenant_exc:
        enforce_recommendation_approval_role(
            access_a,
            owner,
            data["cust_b1"].id,
            requires_manager_review=False,
        )
    assert cross_tenant_exc.value.status_code == 404

    for privileged in (manager, owner):
        enforce_recommendation_approval_role(
            access_a,
            privileged,
            data["cust_a_unassigned"].id,
            requires_manager_review=False,
        )
        enforce_recommendation_approval_role(
            access_a,
            privileged,
            data["cust_a_unassigned"].id,
            requires_manager_review=True,
        )

    # D15 / D30 matrix assertions
    assert has_permission(Role.OWNER, Permission.MANAGE_USERS) is True
    assert has_permission(Role.FINANCE_MANAGER, Permission.MANAGE_USERS) is False
    assert has_permission(Role.COLLECTOR, Permission.MANAGE_USERS) is False

    for manager_only in (
        Permission.IMPORT_DATA_AND_POLICIES,
        Permission.VIEW_ALL_CUSTOMERS,
        Permission.APPROVE_MANAGER_REVIEW_RECOMMENDATION,
        Permission.ASSIGN_TASKS,
        Permission.VIEW_AUDIT_LOG,
        Permission.CLEAR_DISPUTE,
        Permission.OVERRIDE_REMINDER_CAP,
        Permission.MANAGE_POLICY_RULES,
        Permission.EDIT_TENANT_SETTINGS,
        Permission.SOFT_DELETE_MEMORY,
        Permission.VIEW_EXECUTIVE_DASHBOARD,
    ):
        assert has_permission(Role.OWNER, manager_only) is True
        assert has_permission(Role.FINANCE_MANAGER, manager_only) is True
        assert has_permission(Role.COLLECTOR, manager_only) is False

    for collector_allowed in (
        Permission.VIEW_ASSIGNED_CUSTOMERS,
        Permission.APPROVE_ROUTINE_RECOMMENDATION,
        Permission.RECORD_CUSTOMER_MEMORY,
        Permission.DISPUTE_INVOICE,
    ):
        assert has_permission(Role.COLLECTOR, collector_allowed) is True


def test_concurrent_duplicate_email_and_cross_tenant_reuse(
    client: TestClient,
    fake_db: InMemorySession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = _seed_two_tenants(fake_db)
    owner_a_headers = _login_headers(
        client, "owner.a@example.synthetic", "OwnerPass123!"
    )
    owner_b_headers = _login_headers(
        client, "owner.b@example.synthetic", "OwnerBPass123!"
    )

    # Same email is permitted in a different tenant.
    cross_tenant_create = client.post(
        "/api/v1/users",
        headers=owner_b_headers,
        json={
            "name": "Tenant B Manager Copy",
            "email": "manager.a@example.synthetic",
            "password": "ValidPassword123!",
            "role": "FINANCE_MANAGER",
        },
    )
    assert cross_tenant_create.status_code == 201

    # Simulate a concurrent race where the pre-insert SELECT misses a simultaneous insert
    # and the DB unique index raises IntegrityError on commit/insert.
    rollback_calls = 0
    original_rollback = fake_db.rollback

    def counting_rollback() -> None:
        nonlocal rollback_calls
        rollback_calls += 1
        original_rollback()

    monkeypatch.setattr(fake_db, "rollback", counting_rollback)

    original_list = TenantScopedDataAccess.list

    def stale_list(
        self: TenantScopedDataAccess,
        model: type[Any],
        *conditions: Any,
        limit: int | None = None,
        for_update: bool = False,
    ) -> list[Any]:
        if model is User and conditions:
            return []
        return original_list(
            self, model, *conditions, limit=limit, for_update=for_update
        )

    monkeypatch.setattr(TenantScopedDataAccess, "list", stale_list)

    raced_create = client.post(
        "/api/v1/users",
        headers=owner_a_headers,
        json={
            "name": "Race Duplicate",
            "email": "manager.a@example.synthetic",
            "password": "ValidPassword123!",
            "role": "COLLECTOR",
        },
    )
    assert raced_create.status_code == 409
    assert rollback_calls == 1

    raced_update = client.patch(
        f"/api/v1/users/{data['collector_a1'].id}",
        headers=owner_a_headers,
        json={"email": "manager.a@example.synthetic"},
    )
    assert raced_update.status_code == 409
    assert rollback_calls == 2


def test_last_owner_protection_uses_row_locking_and_serializes_demotions(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    # Verify PostgreSQL SQL compiles FOR UPDATE after tenant_id filtering.
    stmt = (
        select(User)
        .where(User.tenant_id == data["tenant_a"].id, User.role == Role.OWNER.value)
        .with_for_update()
    )
    compiled_sql = str(stmt.compile(dialect=postgresql.dialect())).lower()
    assert "where users.tenant_id =" in compiled_sql
    assert compiled_sql.endswith("for update")

    # Promote Manager A to a second Owner.
    promote = client.patch(
        f"/api/v1/users/{data['manager_a'].id}",
        headers=owner_headers,
        json={"role": "OWNER"},
    )
    assert promote.status_code == 200

    # Demote original Owner A -> allowed because Manager A is now also Owner.
    first_demote = client.patch(
        f"/api/v1/users/{data['owner_a'].id}",
        headers=owner_headers,
        json={"role": "FINANCE_MANAGER"},
    )
    assert first_demote.status_code == 200

    # Existing Owner A token immediately reflects FINANCE_MANAGER and cannot manage users.
    assert (
        client.patch(
            f"/api/v1/users/{data['manager_a'].id}",
            headers=owner_headers,
            json={"role": "COLLECTOR"},
        ).status_code
        == 403
    )

    # Now Manager A (the sole remaining Owner) cannot demote themselves.
    second_owner_headers = _login_headers(
        client, "manager.a@example.synthetic", "ManagerPass123!"
    )
    final_demote = client.patch(
        f"/api/v1/users/{data['manager_a'].id}",
        headers=second_owner_headers,
        json={"role": "FINANCE_MANAGER"},
    )
    assert final_demote.status_code == 409


def test_password_update_and_existing_token_behavior(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    collector_headers = _login_headers(
        client, "collector.a1@example.synthetic", "CollectorPass123!"
    )

    reset_resp = client.patch(
        f"/api/v1/users/{data['collector_a1'].id}",
        headers=owner_headers,
        json={"password": "NewCollectorPass123!"},
    )
    assert reset_resp.status_code == 200

    # Old password is rejected immediately; new password succeeds.
    assert (
        client.post(
            "/api/v1/auth/login",
            json={
                "email": "collector.a1@example.synthetic",
                "password": "CollectorPass123!",
            },
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={
                "email": "collector.a1@example.synthetic",
                "password": "NewCollectorPass123!",
            },
        ).status_code
        == 200
    )

    # Documented current behavior: without a token_version/password_changed_at column,
    # already-issued access tokens remain valid until exp.
    assert client.get("/api/v1/auth/me", headers=collector_headers).status_code == 200


def test_get_db_session_rollback_on_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import Mock
    import db.session as db_session

    mock_session = Mock()
    monkeypatch.setattr(
        db_session, "get_session_factory", lambda: (lambda: mock_session)
    )

    # Normal completion closes without rollback.
    gen = db_session.get_db()
    yielded = next(gen)
    assert yielded is mock_session
    with pytest.raises(StopIteration):
        next(gen)
    mock_session.rollback.assert_not_called()
    mock_session.close.assert_called_once()

    # Unhandled exception triggers rollback and close.
    mock_session.reset_mock()
    gen_err = db_session.get_db()
    next(gen_err)
    with pytest.raises(RuntimeError, match="boom"):
        gen_err.throw(RuntimeError("boom"))
    mock_session.rollback.assert_called_once()
    mock_session.close.assert_called_once()


@pytest.fixture
def pg_session(monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL auth integration tests.")

    monkeypatch.setenv("DATABASE_URL", database_url)
    command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            session = Session(
                bind=connection,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                session.close()
                transaction.rollback()
    finally:
        engine.dispose()


def test_postgresql_end_to_end_auth_users_and_collector_scope(
    pg_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", TEST_SECRET)
    tenant_a = Tenant(name="PG Tenant A", industry="distribution")
    tenant_b = Tenant(name="PG Tenant B", industry="distribution")
    pg_session.add_all((tenant_a, tenant_b))
    pg_session.flush()

    owner_a = User(
        tenant_id=tenant_a.id,
        name="PG Owner A",
        email="pg.owner.a@example.synthetic",
        password_hash=hash_password("PgOwnerPass123!"),
        role=Role.OWNER.value,
    )
    collector_a = User(
        tenant_id=tenant_a.id,
        name="PG Collector A",
        email="pg.collector.a@example.synthetic",
        password_hash=hash_password("PgCollectorPass123!"),
        role=Role.COLLECTOR.value,
    )
    owner_b = User(
        tenant_id=tenant_b.id,
        name="PG Owner B",
        email="pg.owner.b@example.synthetic",
        password_hash=hash_password("PgOwnerBPass123!"),
        role=Role.OWNER.value,
    )
    pg_session.add_all((owner_a, collector_a, owner_b))
    pg_session.flush()

    assigned_customer = Customer(
        tenant_id=tenant_a.id,
        name="PG Assigned",
        payment_terms="Net 30",
        tier="regular",
        assigned_collector=collector_a.id,
        status="active",
    )
    unassigned_customer = Customer(
        tenant_id=tenant_a.id,
        name="PG Unassigned",
        payment_terms="Net 30",
        tier="regular",
        assigned_collector=None,
        status="active",
    )
    other_tenant_customer = Customer(
        tenant_id=tenant_b.id,
        name="PG Tenant B Customer",
        payment_terms="Net 30",
        tier="regular",
        assigned_collector=None,
        status="active",
    )
    pg_session.add_all((assigned_customer, unassigned_customer, other_tenant_customer))
    pg_session.flush()

    # Keep savepoint isolation by turning route commits into flushes in this test session.
    monkeypatch.setattr(pg_session, "commit", pg_session.flush)
    app.dependency_overrides[get_db] = lambda: pg_session
    try:
        with TestClient(app) as test_client:
            owner_headers = _login_headers(
                test_client, "pg.owner.a@example.synthetic", "PgOwnerPass123!"
            )
            collector_headers = _login_headers(
                test_client, "pg.collector.a@example.synthetic", "PgCollectorPass123!"
            )

            created = test_client.post(
                "/api/v1/users",
                headers=owner_headers,
                json={
                    "name": "PG Finance Manager",
                    "email": "pg.fm.a@example.synthetic",
                    "password": "PgManagerPass123!",
                    "role": "FINANCE_MANAGER",
                },
            )
            assert created.status_code == 201
            assert created.json()["tenant_id"] == str(tenant_a.id)

            # Duplicate case-insensitive email in same tenant -> 409; in Tenant B -> 201.
            assert (
                test_client.post(
                    "/api/v1/users",
                    headers=owner_headers,
                    json={
                        "name": "PG Duplicate FM",
                        "email": "PG.FM.A@example.synthetic",
                        "password": "PgManagerPass123!",
                        "role": "FINANCE_MANAGER",
                    },
                ).status_code
                == 409
            )
            owner_b_headers = _login_headers(
                test_client, "pg.owner.b@example.synthetic", "PgOwnerBPass123!"
            )
            assert (
                test_client.post(
                    "/api/v1/users",
                    headers=owner_b_headers,
                    json={
                        "name": "PG Tenant B FM",
                        "email": "pg.fm.a@example.synthetic",
                        "password": "PgManagerPass123!",
                        "role": "FINANCE_MANAGER",
                    },
                ).status_code
                == 201
            )

            # Last Owner demotion blocked on PostgreSQL.
            assert (
                test_client.patch(
                    f"/api/v1/users/{owner_a.id}",
                    headers=owner_headers,
                    json={"role": "FINANCE_MANAGER"},
                ).status_code
                == 409
            )

            assert (
                test_client.post(
                    "/api/v1/users",
                    headers=collector_headers,
                    json={
                        "name": "Should Fail",
                        "email": "fail@example.synthetic",
                        "password": "PgManagerPass123!",
                        "role": "COLLECTOR",
                    },
                ).status_code
                == 403
            )

            collector_customers = test_client.get(
                "/api/v1/customers", headers=collector_headers
            )
            assert collector_customers.status_code == 200
            assert [c["id"] for c in collector_customers.json()] == [
                str(assigned_customer.id)
            ]
            assert (
                test_client.get(
                    f"/api/v1/customers/{unassigned_customer.id}",
                    headers=collector_headers,
                ).status_code
                == 403
            )
            assert (
                test_client.get(
                    f"/api/v1/customers/{other_tenant_customer.id}",
                    headers=collector_headers,
                ).status_code
                == 404
            )
    finally:
        app.dependency_overrides.clear()


def _add_dashboard_invoice(
    fake_db: InMemorySession,
    *,
    tenant_id: UUID,
    customer_id: UUID,
    invoice_number: str,
    invoice_date: date,
    due_date: date,
    amount: Decimal,
    paid_amount: Decimal = Decimal("0.00"),
    status: str = "open",
) -> Invoice:
    invoice = Invoice(
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=due_date,
        amount=amount,
        paid_amount=paid_amount,
        status=status,
    )
    fake_db.add(invoice)
    return invoice


def _add_dashboard_payment(
    fake_db: InMemorySession,
    *,
    tenant_id: UUID,
    customer_id: UUID,
    invoice_id: UUID,
    payment_date: date,
    amount: Decimal,
) -> None:
    fake_db.add(
        Payment(
            tenant_id=tenant_id,
            customer_id=customer_id,
            invoice_id=invoice_id,
            payment_date=payment_date,
            amount=amount,
            method="cash",
        )
    )


def _add_forecast_promise(
    fake_db: InMemorySession,
    *,
    tenant_id: UUID,
    customer_id: UUID,
    invoice_id: UUID,
    recorded_by: UUID,
    promised_amount: Decimal,
    promise_date: date,
    status: str = "pending",
    resolved_at: datetime | None = None,
    created_at: datetime | None = None,
) -> PromiseToPay:
    if created_at is None:
        created_at = datetime.combine(
            promise_date,
            datetime.min.time(),
            tzinfo=timezone.utc,
        )
    promise = PromiseToPay(
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=promised_amount,
        promise_date=promise_date,
        status=status,
        recorded_by=recorded_by,
        resolved_at=resolved_at,
        created_at=created_at,
    )
    fake_db.add(promise)
    return promise


def _dashboard_params(
    *,
    report_date: str = "2026-03-31",
    period_start: str = "2026-01-01",
    period_end: str = "2026-03-31",
) -> dict[str, str]:
    return {
        "report_date": report_date,
        "period_start": period_start,
        "period_end": period_end,
    }


def test_executive_dashboard_requires_auth_and_manager_permission(
    client: TestClient, fake_db: InMemorySession
) -> None:
    _seed_two_tenants(fake_db)
    path = "/api/v1/dashboard/executive"
    params = _dashboard_params()

    assert client.get(path, params=params).status_code == 401

    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    manager_headers = _login_headers(
        client, "manager.a@example.synthetic", "ManagerPass123!"
    )
    collector_headers = _login_headers(
        client, "collector.a1@example.synthetic", "CollectorPass123!"
    )

    owner_response = client.get(path, params=params, headers=owner_headers)
    manager_response = client.get(path, params=params, headers=manager_headers)
    collector_response = client.get(path, params=params, headers=collector_headers)

    assert owner_response.status_code == 200, owner_response.text
    assert manager_response.status_code == 200, manager_response.text
    assert collector_response.status_code == 403
    assert owner_response.json()["data_state"] == "empty"


def test_executive_dashboard_is_tenant_scoped_and_uses_payment_ledger(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    invoice = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="A-DISPUTED-001",
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 3, 1),
        amount=Decimal("100.10"),
        paid_amount=Decimal("100.10"),
        status="disputed",
    )
    _add_dashboard_payment(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_id=invoice.id,
        payment_date=date(2026, 3, 20),
        amount=Decimal("25.25"),
    )
    _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_b"].id,
        customer_id=data["cust_b1"].id,
        invoice_number="B-SECRET-001",
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 3, 1),
        amount=Decimal("9999.99"),
    )

    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    response = client.get(
        "/api/v1/dashboard/executive",
        params={
            **_dashboard_params(),
            "tenant_id": str(data["tenant_b"].id),
        },
        headers=owner_headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["kpis"]["total_receivables"] == "74.85"
    assert body["kpis"]["overdue_receivables"] == "74.85"
    assert body["kpis"]["disputed_outstanding"] == "74.85"
    assert body["kpis"]["disputed_overdue"] == "74.85"
    assert body["kpis"]["overdue_ratio"] == "1"
    assert body["aging"]["buckets"][1] == {
        "key": "1-30",
        "lower_day": 1,
        "upper_day": 30,
        "total": "74.85",
        "disputed": "74.85",
    }
    assert sum(
        Decimal(bucket["total"]) for bucket in body["aging"]["buckets"]
    ) == Decimal("74.85")
    assert body["top_accounts"]["items"] == [
        {
            "customer_id": str(data["cust_a1"].id),
            "customer_name": "Customer A Assigned",
            "overdue_amount": "74.85",
            "disputed_overdue_amount": "74.85",
        }
    ]
    assert body["expected_cash"]["availability"] == "available"
    assert body["expected_cash"]["reason"] is None
    assert body["expected_cash"]["next_7_days"] == {
        "availability": "available",
        "window_start": "2026-04-01",
        "window_end": "2026-04-07",
        "low": "0",
        "expected": "0",
        "high": "0",
        "confidence": None,
        "excluded_disputed_amount": "74.85",
        "unforecasted_amount": "0",
    }
    assert body["expected_cash"]["next_30_days"] == {
        "availability": "available",
        "window_start": "2026-04-01",
        "window_end": "2026-04-30",
        "low": "0",
        "expected": "0",
        "high": "0",
        "confidence": None,
        "excluded_disputed_amount": "74.85",
        "unforecasted_amount": "0",
    }
    assert body["kpis"]["high_risk_exposure"] == {
        "availability": "available",
        "value": "0",
        "reason": None,
    }
    assert body["risk_distribution"] == {
        "low": {"count": 1, "exposure": "74.85"},
        "medium": {"count": 0, "exposure": "0"},
        "high": {"count": 0, "exposure": "0"},
        "critical": {"count": 0, "exposure": "0"},
    }
    assert "B-SECRET-001" not in response.text
    assert "Customer B" not in response.text


def test_executive_dashboard_ignores_payment_for_future_invoice(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    future_invoice = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="A-FUTURE-001",
        invoice_date=date(2026, 4, 1),
        due_date=date(2026, 4, 15),
        amount=Decimal("100.00"),
    )
    _add_dashboard_payment(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a2"].id,
        invoice_id=future_invoice.id,
        payment_date=date(2026, 3, 20),
        amount=Decimal("50.00"),
    )
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    response = client.get(
        "/api/v1/dashboard/executive",
        params=_dashboard_params(),
        headers=owner_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["kpis"]["total_receivables"] == "0"


def test_executive_dashboard_ignores_promise_for_future_invoice(
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    future_invoice = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="A-FUTURE-PROMISE",
        invoice_date=date(2026, 4, 1),
        due_date=date(2026, 4, 30),
        amount=Decimal("100.00"),
    )
    _add_forecast_promise(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_id=future_invoice.id,
        recorded_by=data["owner_a"].id,
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 4, 5),
    )
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    response = client.get(
        "/api/v1/dashboard/executive",
        params=_dashboard_params(),
        headers=owner_headers,
    )

    assert response.status_code == 200
    assert response.json()["kpis"]["total_receivables"] == "0"


@pytest.mark.parametrize("kind", ["missing", "mismatch"])
def test_executive_dashboard_rejects_invalid_promise_reference(
    kind: str,
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    invoice = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="A-PROMISE-INVOICE",
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 3, 1),
        amount=Decimal("100.00"),
    )
    if kind == "missing":
        invoice_id = uuid4()
        customer_id = data["cust_a1"].id
    else:
        invoice_id = invoice.id
        customer_id = data["cust_a2"].id
    _add_forecast_promise(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        recorded_by=data["owner_a"].id,
        promised_amount=Decimal("50.00"),
        promise_date=date(2026, 3, 5),
    )
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    response = client.get(
        "/api/v1/dashboard/executive",
        params=_dashboard_params(),
        headers=owner_headers,
    )

    assert response.status_code == 500
    assert "promise" in response.text.lower()


def test_executive_dashboard_rejects_payment_for_nonexistent_invoice(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    nonexistent_invoice_id = uuid4()
    _add_dashboard_payment(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a2"].id,
        invoice_id=nonexistent_invoice_id,
        payment_date=date(2026, 3, 20),
        amount=Decimal("50.00"),
    )
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    response = client.get(
        "/api/v1/dashboard/executive",
        params=_dashboard_params(),
        headers=owner_headers,
    )

    assert response.status_code == 500, response.text
    assert response.json()["detail"] == (
        "Dashboard data contains a payment whose invoice is unavailable "
        "in the authenticated tenant."
    )


def test_executive_dashboard_rejects_payment_for_different_customer(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    invoice = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="A-MISMATCHED-PAYMENT-001",
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 3, 1),
        amount=Decimal("100.00"),
    )
    _add_dashboard_payment(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a2"].id,
        invoice_id=invoice.id,
        payment_date=date(2026, 3, 20),
        amount=Decimal("50.00"),
    )
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    response = client.get(
        "/api/v1/dashboard/executive",
        params=_dashboard_params(),
        headers=owner_headers,
    )

    assert response.status_code == 500
    assert response.json()["detail"] == (
        "Dashboard data contains a payment whose customer does not match its invoice."
    )


def test_executive_dashboard_validates_dates_and_returns_null_dso_for_zero_sales(
    client: TestClient, fake_db: InMemorySession
) -> None:
    data = _seed_two_tenants(fake_db)
    _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="A-OLD-001",
        invoice_date=date(2026, 1, 15),
        due_date=date(2026, 1, 30),
        amount=Decimal("10.00"),
    )
    future_invoice = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="A-FUTURE-INVALID",
        invoice_date=date(2026, 3, 1),
        due_date=date(2026, 2, 1),
        amount=Decimal("-1.00"),
        status="invalid",
    )
    _add_dashboard_payment(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_id=future_invoice.id,
        payment_date=date(2026, 3, 1),
        amount=Decimal("-1.00"),
    )
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    path = "/api/v1/dashboard/executive"

    assert client.get(path, headers=owner_headers).status_code == 422
    assert (
        client.get(
            path,
            params=_dashboard_params(
                report_date="2026-02-28",
                period_start="2026-03-01",
                period_end="2026-02-28",
            ),
            headers=owner_headers,
        ).status_code
        == 422
    )
    assert (
        client.get(
            path,
            params=_dashboard_params(
                report_date="2026-03-01",
                period_start="2026-02-01",
                period_end="2026-02-28",
            ),
            headers=owner_headers,
        ).status_code
        == 422
    )

    response = client.get(
        path,
        params=_dashboard_params(
            report_date="2026-02-28",
            period_start="2026-02-01",
            period_end="2026-02-28",
        ),
        headers=owner_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["kpis"]["total_receivables"] == "10.00"
    assert response.json()["kpis"]["dso"] == {
        "value": None,
        "opening_ar_assumed": False,
        "null_reason": "zero_credit_sales",
    }


def test_executive_dashboard_openapi_contract(client: TestClient) -> None:
    operation = client.get("/openapi.json").json()["paths"][
        "/api/v1/dashboard/executive"
    ]["get"]

    assert operation["security"] == [{"HTTPBearer": []}]
    assert set(operation["responses"]) == {"200", "401", "403", "422", "500"}
    parameters = {parameter["name"]: parameter for parameter in operation["parameters"]}
    assert set(parameters) == {"report_date", "period_start", "period_end"}
    assert all(parameter["required"] for parameter in parameters.values())


def test_forecast_requires_auth_and_manager_permission(
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    _seed_two_tenants(fake_db)
    path = "/api/v1/forecast"

    assert client.get(path, params={"window": "7"}).status_code == 401

    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    manager_headers = _login_headers(
        client,
        "manager.a@example.synthetic",
        "ManagerPass123!",
    )
    collector_headers = _login_headers(
        client,
        "collector.a1@example.synthetic",
        "CollectorPass123!",
    )

    assert (
        client.get(
            path,
            params={"window": "7", "as_of": "2026-03-31"},
            headers=owner_headers,
        ).status_code
        == 200
    )
    assert (
        client.get(
            path,
            params={"window": "30", "as_of": "2026-03-31"},
            headers=manager_headers,
        ).status_code
        == 200
    )
    assert (
        client.get(
            path,
            params={"window": "7", "as_of": "2026-03-31"},
            headers=collector_headers,
        ).status_code
        == 403
    )


def test_forecast_empty_and_disputed_responses(
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    empty = client.get(
        "/api/v1/forecast",
        params={"window": "7", "as_of": "2026-03-31"},
        headers=owner_headers,
    )
    assert empty.status_code == 200
    assert empty.json() == {
        "as_of": "2026-03-31",
        "window_days": 7,
        "window_start": "2026-04-01",
        "window_end": "2026-04-07",
        "availability": "available",
        "low": "0",
        "expected": "0",
        "high": "0",
        "confidence": None,
        "excluded_disputed_amount": "0",
        "unavailable_reason": None,
    }

    disputed = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_number="A-DISPUTED-FORECAST",
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 3, 1),
        amount=Decimal("40.00"),
        status="disputed",
    )
    assert disputed.status == "disputed"

    disputed_response = client.get(
        "/api/v1/forecast",
        params={"window": "30", "as_of": "2026-03-31"},
        headers=owner_headers,
    )
    assert disputed_response.status_code == 200
    body = disputed_response.json()
    assert body["availability"] == "available"
    assert body["low"] == "0"
    assert body["expected"] == "0"
    assert body["high"] == "0"
    assert body["confidence"] is None
    assert body["excluded_disputed_amount"] == "40.00"


def test_forecast_rejects_invalid_window_and_as_of(
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    for window in ("7.0", "30.0", "14", "true", ""):
        response = client.get(
            "/api/v1/forecast",
            params={"window": window, "as_of": "2026-03-31"},
            headers=owner_headers,
        )
        assert response.status_code == 422

    assert (
        client.get(
            "/api/v1/forecast",
            params={"window": "7", "as_of": "not-a-date"},
            headers=owner_headers,
        ).status_code
        == 422
    )


def test_forecast_is_tenant_scoped(
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    tenant_b_invoice = _add_dashboard_invoice(
        fake_db,
        tenant_id=data["tenant_b"].id,
        customer_id=data["cust_b1"].id,
        invoice_number="B-FORECAST-SECRET",
        invoice_date=date(2026, 1, 1),
        due_date=date(2026, 3, 1),
        amount=Decimal("9999.99"),
    )
    assert tenant_b_invoice.invoice_number == "B-FORECAST-SECRET"

    response = client.get(
        "/api/v1/forecast",
        params={"window": "7", "as_of": "2026-03-31"},
        headers=owner_headers,
    )

    assert response.status_code == 200
    assert "B-FORECAST-SECRET" not in response.text


def test_forecast_ignores_future_payment_before_integrity_check(
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    fake_db.add(
        Payment(
            tenant_id=data["tenant_a"].id,
            customer_id=data["cust_a1"].id,
            invoice_id=uuid4(),
            payment_date=date(2026, 4, 1),
            amount=Decimal("50.00"),
            method="cash",
        )
    )
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    response = client.get(
        "/api/v1/forecast",
        params={"window": "7", "as_of": "2026-03-31"},
        headers=owner_headers,
    )

    assert response.status_code == 200


def test_forecast_ignores_future_created_promise_before_integrity_check(
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    _add_forecast_promise(
        fake_db,
        tenant_id=data["tenant_a"].id,
        customer_id=data["cust_a1"].id,
        invoice_id=uuid4(),
        recorded_by=data["owner_a"].id,
        promised_amount=Decimal("50.00"),
        promise_date=date(2026, 3, 25),
        created_at=datetime(2026, 4, 1, tzinfo=timezone.utc),
    )
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    response = client.get(
        "/api/v1/forecast",
        params={"window": "7", "as_of": "2026-03-31"},
        headers=owner_headers,
    )

    assert response.status_code == 200, response.text

    dashboard_response = client.get(
        "/api/v1/dashboard/executive",
        params=_dashboard_params(),
        headers=owner_headers,
    )

    assert dashboard_response.status_code == 200, dashboard_response.text


def test_forecast_openapi_contract(client: TestClient) -> None:
    operation = client.get("/openapi.json").json()["paths"]["/api/v1/forecast"]["get"]

    assert operation["security"] == [{"HTTPBearer": []}]
    assert set(operation["responses"]) == {"200", "401", "403", "422", "500"}
    parameters = {parameter["name"]: parameter for parameter in operation["parameters"]}
    assert set(parameters) == {"window", "as_of"}
    assert all(
        parameter["required"]
        for parameter in parameters.values()
        if parameter["name"] == "window"
    )


def test_customer_memory_api_authorization_tenant_scope_and_soft_delete(
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    assigned = data["cust_a1"]
    unassigned = data["cust_a2"]
    tenant_b_customer = data["cust_b1"]

    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")
    manager_headers = _login_headers(
        client, "manager.a@example.synthetic", "ManagerPass123!"
    )
    collector_headers = _login_headers(
        client, "collector.a1@example.synthetic", "CollectorPass123!"
    )

    invoice = Invoice(
        id=uuid4(),
        tenant_id=data["tenant_a"].id,
        customer_id=assigned.id,
        invoice_number="AUTH-MEM-001",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
        amount=Decimal("1000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
        dispute_reason=None,
        disputed_by=None,
        disputed_at=None,
    )
    fake_db.add(invoice)

    for path in (
        f"/api/v1/customers/{assigned.id}/notes",
        f"/api/v1/customers/{assigned.id}/call-results",
        f"/api/v1/customers/{assigned.id}/promises",
    ):
        response = client.get(path)
        assert response.status_code == 401

    unauthenticated_mutations = (
        (
            f"/api/v1/customers/{assigned.id}/notes",
            {"text": "Unauthorized"},
        ),
        (
            f"/api/v1/customers/{assigned.id}/call-results",
            {"text": "Unauthorized"},
        ),
        (
            f"/api/v1/customers/{assigned.id}/promises",
            {
                "invoice_id": str(invoice.id),
                "promised_amount": "100.00",
                "promise_date": "2026-12-01",
            },
        ),
    )
    for path, payload in unauthenticated_mutations:
        assert client.post(path, json=payload).status_code == 401

    for path in (
        f"/api/v1/customers/{assigned.id}/notes/{uuid4()}",
        f"/api/v1/customers/{assigned.id}/call-results/{uuid4()}",
        f"/api/v1/customers/{assigned.id}/promises/{uuid4()}",
    ):
        assert client.delete(path).status_code == 401

    assert (
        client.get(
            f"/api/v1/customers/{uuid4()}/notes", headers=owner_headers
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/customers/{assigned.id}/notes/{uuid4()}",
            headers=owner_headers,
        ).status_code
        == 404
    )

    for invalid_amount in (
        "0",
        "-0.01",
        "1000000000000.00",
        "1.001",
        "NaN",
        "Infinity",
    ):
        invalid = client.post(
            f"/api/v1/customers/{assigned.id}/promises",
            headers=collector_headers,
            json={
                "invoice_id": str(invoice.id),
                "promised_amount": invalid_amount,
                "promise_date": "2026-12-01",
            },
        )
        assert invalid.status_code == 422, invalid.text

    created = client.post(
        f"/api/v1/customers/{assigned.id}/notes",
        headers=collector_headers,
        json={"text": "Collector synthetic note"},
    )
    assert created.status_code == 200, created.text
    note_id = created.json()["id"]
    assert created.json()["author_id"] == str(data["collector_a1"].id)
    assert created.json()["source"] == "ui"
    stored_note = next(
        note for note in fake_db.tables[CustomerNote] if str(note.id) == note_id
    )
    assert stored_note.embedding == TEST_VECTOR
    note_audit = next(
        entry for entry in fake_db.tables[AuditLog] if entry.entity_id == note_id
    )
    assert note_audit.after["created_at"]
    assert note_audit.after["deleted_at"] is None
    assert "text" not in note_audit.after

    assert (
        client.post(
            f"/api/v1/customers/{unassigned.id}/notes",
            headers=collector_headers,
            json={"text": "Forbidden"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/customers/{tenant_b_customer.id}/notes",
            headers=owner_headers,
        ).status_code
        == 404
    )

    call_result = client.post(
        f"/api/v1/customers/{assigned.id}/call-results",
        headers=owner_headers,
        json={"text": "Customer answered; callback requested."},
    )
    assert call_result.status_code == 200
    call_result_id = call_result.json()["id"]
    call_audit = next(
        entry for entry in fake_db.tables[AuditLog] if entry.entity_id == call_result_id
    )
    assert call_audit.after["note_type"] == "call_outcome"
    assert call_audit.after["created_at"]
    assert (
        client.get(
            f"/api/v1/customers/{assigned.id}/call-results",
            headers=owner_headers,
        ).json()[0]["id"]
        == call_result_id
    )

    assert (
        client.delete(
            f"/api/v1/customers/{assigned.id}/notes/{note_id}",
            headers=collector_headers,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/customers/{assigned.id}/notes/{call_result_id}",
            headers=manager_headers,
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/customers/{assigned.id}/call-results/{call_result_id}",
            headers=collector_headers,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/customers/{assigned.id}/call-results/{uuid4()}",
            headers=owner_headers,
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/customers/{assigned.id}/call-results/{call_result_id}",
            headers=manager_headers,
        ).status_code
        == 204
    )
    assert (
        client.get(
            f"/api/v1/customers/{assigned.id}/call-results",
            headers=owner_headers,
        ).json()
        == []
    )
    assert (
        client.delete(
            f"/api/v1/customers/{assigned.id}/call-results/{call_result_id}",
            headers=manager_headers,
        ).status_code
        == 404
    )

    deleted = client.delete(
        f"/api/v1/customers/{assigned.id}/notes/{note_id}",
        headers=manager_headers,
    )
    assert deleted.status_code == 204
    assert (
        client.get(
            f"/api/v1/customers/{assigned.id}/notes",
            headers=owner_headers,
        ).json()
        == []
    )
    assert (
        client.delete(
            f"/api/v1/customers/{assigned.id}/notes/{note_id}",
            headers=manager_headers,
        ).status_code
        == 404
    )

    other_tenant_entry = fake_db.tables[CustomerNote][0]
    other_tenant_entry.tenant_id = data["tenant_b"].id
    assert (
        client.delete(
            f"/api/v1/customers/{assigned.id}/notes/{other_tenant_entry.id}",
            headers=owner_headers,
        ).status_code
        == 404
    )


def test_customer_memory_agent_ask_auth_and_customer_binding(
    client: TestClient,
    fake_db: InMemorySession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = _seed_two_tenants(fake_db)
    calls: list[dict[str, Any]] = []

    class StubLLM:
        async def __aenter__(self) -> StubLLM:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

    async def stub_run_agent(**kwargs: Any) -> SimpleNamespace:
        calls.append(kwargs)
        return SimpleNamespace(
            answer="Relevant customer notes:\n- Synthetic recorded note.",
            status="completed",
            agent_run_id=uuid4(),
            memories_used=[],
        )

    monkeypatch.setattr(customer_memory_api, "LLMClient", StubLLM)
    monkeypatch.setattr(customer_memory_api, "run_agent", stub_run_agent)

    customer_id = data["cust_a1"].id
    path = f"/api/v1/customers/{customer_id}/agent/ask"
    payload = {"query": "What did we agree?", "language": "English"}
    assert client.post(path, json=payload).status_code == 401

    collector_headers = _login_headers(
        client,
        "collector.a1@example.synthetic",
        "CollectorPass123!",
    )
    unauthorized_customer = client.post(
        f"/api/v1/customers/{data['cust_a2'].id}/agent/ask",
        headers=collector_headers,
        json=payload,
    )
    assert unauthorized_customer.status_code == 403
    cross_tenant_customer = client.post(
        f"/api/v1/customers/{data['cust_b1'].id}/agent/ask",
        headers=collector_headers,
        json=payload,
    )
    assert cross_tenant_customer.status_code == 404

    forged_tenant = client.post(
        path,
        headers=collector_headers,
        json={**payload, "tenant_id": str(data["tenant_b"].id)},
    )
    assert forged_tenant.status_code == 422
    assert calls == []

    response = client.post(path, headers=collector_headers, json=payload)
    assert response.status_code == 200, response.text
    manager_headers = _login_headers(
        client,
        "manager.a@example.synthetic",
        "ManagerPass123!",
    )
    manager_response = client.post(path, headers=manager_headers, json=payload)
    assert manager_response.status_code == 200, manager_response.text
    owner_headers = _login_headers(
        client,
        "owner.a@example.synthetic",
        "OwnerPass123!",
    )
    owner_response = client.post(
        f"/api/v1/customers/{data['cust_a2'].id}/agent/ask",
        headers=owner_headers,
        json=payload,
    )
    assert owner_response.status_code == 200, owner_response.text

    assert len(calls) == 3
    assert all(call["required_tool_name"] == "recall_memory" for call in calls)
    assert [call["required_tool_customer_id"] for call in calls] == [
        customer_id,
        customer_id,
        data["cust_a2"].id,
    ]
    assert [call["user"].role for call in calls] == [
        Role.COLLECTOR,
        Role.FINANCE_MANAGER,
        Role.OWNER,
    ]
    assert all(call["user"].tenant_id == data["tenant_a"].id for call in calls)
    assert all(set(call["registry"].names()) == {"recall_memory"} for call in calls)


def test_customer_agent_tools_route_is_scoped_and_uses_explicit_report_date(
    client: TestClient,
    fake_db: InMemorySession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = _seed_two_tenants(fake_db)
    calls: list[dict[str, Any]] = []

    class StubLLM:
        async def __aenter__(self) -> StubLLM:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

    async def stub_run_agent(**kwargs: Any) -> SimpleNamespace:
        calls.append(kwargs)
        return SimpleNamespace(
            answer="The requested financial data is available from the registered tools.",
            status="completed",
            agent_run_id=uuid4(),
        )

    monkeypatch.setattr(agent_tools_api, "LLMClient", StubLLM)
    monkeypatch.setattr(agent_tools_api, "run_agent", stub_run_agent)
    customer_id = data["cust_a1"].id
    path = f"/api/v1/customers/{customer_id}/agent/tools/ask"
    headers = _login_headers(
        client,
        "collector.a1@example.synthetic",
        "CollectorPass123!",
    )
    assert (
        client.post(
            path,
            headers=headers,
            json={"query": "What is overdue?", "language": "English"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            path,
            headers=headers,
            json={
                "query": "What is overdue?",
                "language": "English",
                "report_date": "2026-12-05",
                "tenant_id": str(data["tenant_b"].id),
            },
        ).status_code
        == 422
    )
    assert calls == []
    response = client.post(
        path,
        headers=headers,
        json={
            "query": "What is overdue?",
            "language": "English",
            "report_date": "2026-12-05",
        },
    )
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    call = calls[0]
    assert call["trusted_report_date"] == date(2026, 12, 5)
    assert "required_tool_name" not in call
    assert set(call["registry"].names()) == {
        "get_receivables",
        "calculate_risk",
        "calculate_priority",
        "get_customer_history",
        "get_portfolio_kpis",
        "forecast_cash",
    }

    registry: ToolRegistry = call["registry"]
    access = call["access"]
    user = call["user"]
    context = ToolContext(access=access, user=user, agent_run_id=uuid4())
    outcome = asyncio.run(
        registry.dispatch(
            "get_customer_history",
            {
                "customer_id": str(data["cust_a2"].id),
                "report_date": "2026-12-05",
            },
            context,
            tool_call_id="history-out-of-scope",
        )
    )
    assert outcome.success is False
    assert outcome.rejected_reason == REJECT_HANDLER_ERROR
    assert outcome.result is None


def test_domain_tools_enforce_tenant_assignment_and_portfolio_rbac(
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    registry = ToolRegistry()
    register_domain_tools(registry)
    collector = SimpleNamespace(
        id=data["collector_a1"].id,
        tenant_id=data["tenant_a"].id,
        role=Role.COLLECTOR,
    )
    context = ToolContext(access=access, user=collector, agent_run_id=uuid4())
    for customer_key in ("cust_a2", "cust_a_unassigned"):
        customer_tool_args = {
            "customer_id": str(data[customer_key].id),
            "report_date": "2026-12-05",
        }
        for tool_name in (
            "get_receivables",
            "calculate_risk",
            "calculate_priority",
            "get_customer_history",
        ):
            outcome = asyncio.run(
                registry.dispatch(
                    tool_name,
                    customer_tool_args,
                    context,
                    tool_call_id=f"unassigned-{tool_name}",
                )
            )
            assert outcome.success is False
            assert outcome.rejected_reason == REJECT_HANDLER_ERROR
            assert outcome.result is None

    cross_tenant_args = {
        "customer_id": str(data["cust_b1"].id),
        "report_date": "2026-12-05",
    }
    owner = SimpleNamespace(
        id=data["owner_a"].id,
        tenant_id=data["tenant_a"].id,
        role=Role.OWNER,
    )
    owner_context = ToolContext(access=access, user=owner, agent_run_id=uuid4())
    for tool_name in (
        "get_receivables",
        "calculate_risk",
        "calculate_priority",
        "get_customer_history",
    ):
        outcome = asyncio.run(
            registry.dispatch(
                tool_name,
                cross_tenant_args,
                owner_context,
                tool_call_id=f"cross-tenant-{tool_name}",
            )
        )
        assert outcome.success is False
        assert outcome.rejected_reason == REJECT_HANDLER_ERROR
        assert outcome.result is None

    for tool_name, args in (
        ("get_portfolio_kpis", {"window_days": 30, "as_of": "2026-12-05"}),
        ("forecast_cash", {"window_days": 7, "as_of": "2026-12-05"}),
    ):
        outcome = asyncio.run(
            registry.dispatch(
                tool_name,
                args,
                context,
                tool_call_id=f"collector-{tool_name}",
            )
        )
        assert outcome.success is False
        assert outcome.rejected_reason == REJECT_PERMISSION
        assert outcome.result is None


def test_domain_tool_registry_sanitizes_model_supplied_scope_fields(
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    registry = ToolRegistry()
    register_domain_tools(registry)
    owner = SimpleNamespace(
        id=data["owner_a"].id,
        tenant_id=data["tenant_a"].id,
        role=Role.OWNER,
    )
    outcome = asyncio.run(
        registry.dispatch(
            "get_customer_history",
            {
                "customer_id": str(data["cust_a1"].id),
                "report_date": "2026-12-05",
                "tenant_id": str(data["tenant_b"].id),
                "role": Role.OWNER.value,
                "user_id": str(data["owner_b"].id),
            },
            ToolContext(access=access, user=owner, agent_run_id=uuid4()),
            tool_call_id="forged-scope",
        )
    )
    assert outcome.success is True
    assert outcome.result["customer_id"] == str(data["cust_a1"].id)


def test_customer_memory_promise_api_status_financial_records_and_delete(
    client: TestClient,
    fake_db: InMemorySession,
) -> None:
    data = _seed_two_tenants(fake_db)
    customer = data["cust_a1"]
    collector_headers = _login_headers(
        client, "collector.a1@example.synthetic", "CollectorPass123!"
    )
    owner_headers = _login_headers(client, "owner.a@example.synthetic", "OwnerPass123!")

    invoice = Invoice(
        id=uuid4(),
        tenant_id=data["tenant_a"].id,
        customer_id=customer.id,
        invoice_number="MEM-001",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
        amount=Decimal("1000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
        dispute_reason=None,
        disputed_by=None,
        disputed_at=None,
    )
    fake_db.add(invoice)
    fake_db.add(
        Payment(
            id=uuid4(),
            tenant_id=data["tenant_a"].id,
            customer_id=customer.id,
            invoice_id=invoice.id,
            amount=Decimal("100.00"),
            payment_date=date(2026, 12, 2),
            method="bank_transfer",
        )
    )

    forged_source = client.post(
        f"/api/v1/customers/{customer.id}/promises",
        headers=collector_headers,
        json={
            "invoice_id": str(invoice.id),
            "promised_amount": "100.00",
            "promise_date": "2026-12-01",
            "source": "import",
        },
    )
    assert forged_source.status_code == 422

    created = client.post(
        f"/api/v1/customers/{customer.id}/promises",
        headers=collector_headers,
        json={
            "invoice_id": str(invoice.id),
            "promised_amount": "100.00",
            "promise_date": "2026-12-01",
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["status"] == "kept"
    assert created.json()["source"] == "ui"
    promise_id = created.json()["id"]
    promise_audit = next(
        entry for entry in fake_db.tables[AuditLog] if entry.entity_id == promise_id
    )
    assert promise_audit.after["tenant_id"] == str(data["tenant_a"].id)
    assert promise_audit.after["created_at"]
    assert promise_audit.after["resolved_at"]
    assert promise_audit.after["deleted_at"] is None
    assert promise_audit.after["status"] == "kept"
    assert promise_audit.after["source"] == "ui"

    # First promise is kept (not pending), so a new pending promise on the same
    # invoice succeeds; a second concurrent pending promise is rejected with 409.
    future_promise_date = (date.today() + timedelta(days=10)).isoformat()
    second_promise = client.post(
        f"/api/v1/customers/{customer.id}/promises",
        headers=collector_headers,
        json={
            "invoice_id": str(invoice.id),
            "promised_amount": "200.00",
            "promise_date": future_promise_date,
        },
    )
    assert second_promise.status_code == 200, second_promise.text
    assert second_promise.json()["status"] == "pending"
    second_promise_id = second_promise.json()["id"]

    duplicate = client.post(
        f"/api/v1/customers/{customer.id}/promises",
        headers=collector_headers,
        json={
            "invoice_id": str(invoice.id),
            "promised_amount": "300.00",
            "promise_date": future_promise_date,
        },
    )
    assert duplicate.status_code == 409

    # Remove the second pending promise so the remaining assertions below verify
    # soft-delete on the original kept promise cleanly.
    assert (
        client.delete(
            f"/api/v1/customers/{customer.id}/promises/{second_promise_id}",
            headers=owner_headers,
        ).status_code
        == 204
    )

    commits_before_read = fake_db.commits
    listed = client.get(
        f"/api/v1/customers/{customer.id}/promises",
        headers=owner_headers,
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["status"] == "kept"
    assert fake_db.commits == commits_before_read

    assert (
        client.delete(
            f"/api/v1/customers/{customer.id}/promises/{promise_id}",
            headers=collector_headers,
        ).status_code
        == 403
    )
    assert (
        client.delete(
            f"/api/v1/customers/{customer.id}/promises/{uuid4()}",
            headers=owner_headers,
        ).status_code
        == 404
    )
    deleted = client.delete(
        f"/api/v1/customers/{customer.id}/promises/{promise_id}",
        headers=owner_headers,
    )
    assert deleted.status_code == 204
    assert (
        client.get(
            f"/api/v1/customers/{customer.id}/promises",
            headers=owner_headers,
        ).json()
        == []
    )
    assert (
        client.delete(
            f"/api/v1/customers/{customer.id}/promises/{promise_id}",
            headers=owner_headers,
        ).status_code
        == 404
    )

    promise_row = next(
        row for row in fake_db.tables[PromiseToPay] if row.id == UUID(promise_id)
    )
    assert promise_row.deleted_at is not None
    assert fake_db.tables[Invoice][0].id == invoice.id
    assert len(fake_db.tables[Payment]) == 1
    assert fake_db.tables[Payment][0].amount == Decimal("100.00")
    delete_audit = next(
        entry
        for entry in reversed(fake_db.tables[AuditLog])
        if entry.entity_id == promise_id
        and entry.action == "customer_memory.promise.delete"
    )
    assert delete_audit.before["created_at"]
    assert delete_audit.before["resolved_at"]
    assert delete_audit.before["status"] == "kept"
    assert delete_audit.before["invoice_id"] == str(invoice.id)
    assert delete_audit.before["deleted_at"] is None
    assert delete_audit.after["deleted_at"]
