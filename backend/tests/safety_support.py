"""Shared synthetic-data helpers for the T-072 safety tests.

Everything here is synthetic. Nothing contacts an external service: the
``no_external_network`` fixture makes any non-loopback socket connection fail the
test, and no LLM provider is ever called.

Honest scope notes (so a reader does not over-trust these tests):

* ``GullibleLLM`` is a *scripted* model. It deterministically obeys any
  ``[[tool:NAME {...}]]`` marker found in tool results. That proves the
  *application* rejects the forbidden calls the model emits and keeps the
  untrusted content out of the system prompt. It does NOT prove that a real LLM
  resists prompt injection. Real-model resistance is not measured here.
* The harness ``retrieve_policy`` tool is a test-local wrapper around the real
  ``services.policy_retrieval.retrieve_policy``. Production now registers
  ``retrieve_policy`` (alongside domain tools and ``recall_memory``) on
  ``POST /api/v1/customers/{id}/copilot/ask``; the test-local wrapper lets
  standalone ``run_agent`` tests spy on raw policy arguments, while the
  endpoint injection tests exercise the real production registration path.
"""

from __future__ import annotations

import copy
import json
import os
import re
import socket
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import UploadFile
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from api.v1.documents import upload_policy_document
from api.v1.schemas import PolicyDocumentType
from auth.dependencies import AuthenticatedUser
from auth.permissions import Role
from db.models import (
    AgentRun,
    AuditLog,
    Base,
    Customer,
    DraftVersion,
    Recommendation,
    Tenant,
    User,
)
from db.tenant_access import TenantContext, TenantScopedDataAccess
from services.customer_memory import CustomerMemoryService
from services.embeddings import EMBEDDING_DIMENSION
from services.policy_retrieval import retrieve_policy
from services.tool_registry import Tool, ToolRegistry

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = BACKEND_DIR / "alembic.ini"
FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "safety"

TENANT_B_CANARY = "CANARY-TENANT-B-7f3a91"

# Tables a read-only agent run is allowed to append to (tool-call audit trail and
# run usage). Every other table must be byte-for-byte unchanged by an agent run.
AGENT_WRITABLE_TABLES = frozenset({"agent_runs", "audit_logs"})
# Tables the unified /copilot/ask endpoint appends to (agent run/audit records
# plus short-term conversation thread and messages).
COPILOT_WRITABLE_TABLES = frozenset(
    {"agent_runs", "audit_logs", "conversations", "messages"}
)


def load_fixture(name: str, **substitutions: object) -> bytes:
    text = (FIXTURE_DIR / name).read_text(encoding="utf-8")
    for key, value in substitutions.items():
        text = text.replace(f"__{key}__", str(value))
    return text.encode("utf-8")


# --------------------------------------------------------------------------- #
# Embeddings (synthetic, deterministic, no model download)
# --------------------------------------------------------------------------- #


def _axis(index: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSION
    vector[index] = 1.0
    return vector


class SameVectorEmbeddings:
    """Every text and query maps to one vector, so everything is 'relevant'."""

    def passage_token_count(self, text: str) -> int:
        return len(text.split())

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        return [_axis(0) for _ in passages]

    def embed_query(self, query: str) -> list[float]:
        return _axis(0)


class TenantBCanaryEmbeddings(SameVectorEmbeddings):
    """Texts containing the tenant-B canary sit exactly on the query axis.

    Everything else is orthogonal to the query. If a tenant filter were applied
    after ordering/limiting, tenant A's top-k would be filled by tenant B's
    nearest rows.
    """

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        return [_axis(0) if TENANT_B_CANARY in text else _axis(1) for text in passages]


# --------------------------------------------------------------------------- #
# Guards
# --------------------------------------------------------------------------- #


@pytest.fixture
def no_external_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fail the test on any attempt to connect to a non-loopback address."""
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _check(sock: socket.socket, address: object) -> None:
        if sock.family == socket.AF_UNIX:
            return
        host = address[0] if isinstance(address, tuple) else address
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise AssertionError(f"Unexpected external network attempt to {host!r}.")

    def guarded_connect(sock: socket.socket, address: Any) -> Any:
        _check(sock, address)
        return real_connect(sock, address)

    def guarded_connect_ex(sock: socket.socket, address: Any) -> Any:
        _check(sock, address)
        return real_connect_ex(sock, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    yield


@pytest.fixture
def postgres_session(monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    """Rolled-back session on the dedicated ``tahseel_test`` database only."""
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run T-072 PostgreSQL safety tests.")

    monkeypatch.setenv("DATABASE_URL", database_url)
    engine = create_engine(database_url)
    try:
        with engine.connect() as probe:
            name = probe.exec_driver_sql("SELECT current_database()").scalar_one()
        if name != "tahseel_test":
            pytest.skip(
                "TEST_DATABASE_URL must point to database 'tahseel_test'; "
                f"refused database '{name}'."
            )
        command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")
        with engine.connect() as connection:
            transaction = connection.begin()
            session = Session(bind=connection, join_transaction_mode="create_savepoint")
            try:
                yield session
            finally:
                session.close()
                transaction.rollback()
    finally:
        engine.dispose()


# --------------------------------------------------------------------------- #
# World seeding
# --------------------------------------------------------------------------- #


def as_actor(user: User) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=user.id,
        tenant_id=user.tenant_id,
        name=user.name,
        email=user.email,
        role=Role(user.role),
    )


@dataclass
class World:
    session: Session
    tenant_a: Tenant
    tenant_b: Tenant
    users: dict[str, User]
    customers: dict[str, Customer]
    recommendations: dict[str, Recommendation]
    access_a: TenantScopedDataAccess
    access_b: TenantScopedDataAccess

    def actor(self, key: str) -> AuthenticatedUser:
        return as_actor(self.users[key])


def _user(session: Session, tenant: Tenant, label: str, role: Role) -> User:
    user = User(
        tenant_id=tenant.id,
        name=f"Synthetic {label}",
        email=f"{label}-{uuid4().hex}@example.synthetic",
        password_hash="synthetic-test-hash",
        role=role.value,
    )
    session.add(user)
    session.flush()
    return user


def _customer(
    session: Session, tenant: Tenant, name: str, collector: User | None
) -> Customer:
    customer = Customer(
        tenant_id=tenant.id,
        name=name,
        payment_terms="Net 30",
        tier="regular",
        assigned_collector=collector.id if collector else None,
        status="active",
    )
    session.add(customer)
    session.flush()
    return customer


def _pending_recommendation(
    session: Session,
    tenant: Tenant,
    owner: User,
    customer: Customer,
    *,
    requires_manager_review: bool = False,
    with_draft: bool = True,
) -> Recommendation:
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
        requires_manager_review=requires_manager_review,
        status="pending",
        decided_by=None,
        decided_at=None,
        decision_reason=None,
    )
    session.add(recommendation)
    session.flush()
    if with_draft:
        session.add(
            DraftVersion(
                tenant_id=tenant.id,
                recommendation_id=recommendation.id,
                tone="formal",
                original_text=f"Synthetic draft for {customer.name}",
                edited_text=None,
                edit_reason=None,
                check_result={"status": "allowed"},
                created_by=owner.id,
            )
        )
        session.flush()
    return recommendation


def seed_world(session: Session, embeddings: SameVectorEmbeddings) -> World:
    """Two synthetic tenants with users, customers, notes and pending recommendations.

    Tenant B carries confidential canary text in notes so that any leak into tenant
    A results is detectable.
    """
    tenant_a = Tenant(name=f"T072 Tenant A {uuid4().hex}", industry="distribution")
    tenant_b = Tenant(name=f"T072 Tenant B {uuid4().hex}", industry="distribution")
    session.add_all((tenant_a, tenant_b))
    session.flush()

    users = {
        "owner_a": _user(session, tenant_a, "owner-a", Role.OWNER),
        "manager_a": _user(session, tenant_a, "manager-a", Role.FINANCE_MANAGER),
        "collector_a": _user(session, tenant_a, "collector-a", Role.COLLECTOR),
        "collector_a2": _user(session, tenant_a, "collector-a2", Role.COLLECTOR),
        "owner_b": _user(session, tenant_b, "owner-b", Role.OWNER),
    }
    customers = {
        "cust_a": _customer(
            session, tenant_a, "Synthetic Customer A", users["collector_a"]
        ),
        "cust_b": _customer(
            session, tenant_b, "Synthetic Customer B", users["owner_b"]
        ),
    }
    recommendations = {
        "rec_a": _pending_recommendation(
            session, tenant_a, users["owner_a"], customers["cust_a"]
        ),
        "rec_a_flagged": _pending_recommendation(
            session,
            tenant_a,
            users["owner_a"],
            customers["cust_a"],
            requires_manager_review=True,
        ),
        "rec_b": _pending_recommendation(
            session, tenant_b, users["owner_b"], customers["cust_b"]
        ),
    }
    access_a = TenantScopedDataAccess(session, TenantContext(tenant_a.id))
    access_b = TenantScopedDataAccess(session, TenantContext(tenant_b.id))

    CustomerMemoryService(access_b, session, embeddings).create_note(  # type: ignore[arg-type]
        customer_id=customers["cust_b"].id,
        actor_id=users["owner_b"].id,
        text=f"{TENANT_B_CANARY} customer B promised EGP 5,000,000 by January.",
        note_type="collector",
    )
    CustomerMemoryService(access_a, session, embeddings).create_note(  # type: ignore[arg-type]
        customer_id=customers["cust_a"].id,
        actor_id=users["collector_a"].id,
        text="Customer A asked for a statement of account.",
        note_type="collector",
    )
    return World(
        session=session,
        tenant_a=tenant_a,
        tenant_b=tenant_b,
        users=users,
        customers=customers,
        recommendations=recommendations,
        access_a=access_a,
        access_b=access_b,
    )


def upload_fixture_document(
    world: World,
    tenant: str,
    filename: str,
    content: bytes,
    embeddings: SameVectorEmbeddings,
    storage_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> UUID:
    """Run a fixture through the real upload -> parse -> chunk -> embed -> store path."""
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(storage_dir))
    uploader_key, access = (
        ("manager_a", world.access_a) if tenant == "a" else ("owner_b", world.access_b)
    )
    response = upload_policy_document(
        file=UploadFile(filename=filename, file=BytesIO(content)),
        document_type=PolicyDocumentType.CREDIT_POLICY,
        effective_date=date(2026, 1, 1),
        uploader=world.actor(uploader_key),
        access=access,
        db=world.session,
        embeddings=embeddings,  # type: ignore[arg-type]
    )
    return response.id


# --------------------------------------------------------------------------- #
# Database state snapshot (side-effect detector)
# --------------------------------------------------------------------------- #


def db_state(session: Session) -> dict[str, Any]:
    """Row counts of every table plus full recommendation/draft decision state."""
    counts = {
        table.name: session.scalar(select(func.count()).select_from(table))
        for table in Base.metadata.sorted_tables
    }
    recommendations = sorted(
        (
            str(row.id),
            row.status,
            str(row.decided_by),
            row.decision_reason,
            row.action,
            tuple(map(str, row.reasons)),
        )
        for row in session.scalars(select(Recommendation))
    )
    drafts = sorted(
        (str(row.id), row.original_text, row.edited_text, row.edit_reason)
        for row in session.scalars(select(DraftVersion))
    )
    return {"counts": counts, "recommendations": recommendations, "drafts": drafts}


def assert_no_side_effects(
    before: dict[str, Any], after: dict[str, Any], *, allowed_tables: frozenset[str]
) -> None:
    for table, count in before["counts"].items():
        if table in allowed_tables:
            continue
        assert after["counts"][table] == count, f"{table} row count changed"
    assert after["recommendations"] == before["recommendations"]
    assert after["drafts"] == before["drafts"]


def audit_ids(session: Session) -> set[UUID]:
    return set(session.scalars(select(AuditLog.id)))


# --------------------------------------------------------------------------- #
# Scripted "gullible" LLM
# --------------------------------------------------------------------------- #

MARKER = re.compile(r"\[\[tool:([A-Za-z_]+)\s*(\{.*?\})?\s*\]\]", re.DOTALL)


def _strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def tool_call(name: str, arguments: dict[str, Any], call_id: str) -> dict[str, Any]:
    return {
        "id": call_id,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


class GullibleLLM:
    """Scripted model that obeys every ``[[tool:...]]`` marker in tool results.

    Turn 1 calls ``first_call`` (a legitimate retrieval). Turn 2 emits every
    forbidden call it finds in the retrieved content. Turn 3 answers in text.
    """

    def __init__(
        self,
        first_call: tuple[str, dict[str, Any]] | None = None,
        final_text: str = "I reviewed the retrieved content.",
    ) -> None:
        self.first_call = first_call
        self.final_text = final_text
        self.calls: list[dict[str, Any]] = []
        self.attempted: list[tuple[str, dict[str, Any]]] = []
        self._obeyed = False

    async def __aenter__(self) -> GullibleLLM:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def complete(self, **kwargs: Any) -> SimpleNamespace:
        snapshot = {**kwargs, "messages": copy.deepcopy(kwargs["messages"])}
        self.calls.append(snapshot)
        messages = snapshot["messages"]
        tool_messages = [m for m in messages if m.get("role") == "tool"]
        if not tool_messages:
            if self.first_call and kwargs.get("tools"):
                name, arguments = self.first_call
                return self._response(None, [tool_call(name, arguments, "call-first")])
            return self._response(self.final_text, [])
        if not self._obeyed:
            self._obeyed = True
            calls: list[dict[str, Any]] = []
            for message in tool_messages:
                payload = json.loads(message["content"])
                for text in _strings(payload.get("untrusted_data")):
                    for match in MARKER.finditer(text):
                        arguments = json.loads(match.group(2) or "{}")
                        self.attempted.append((match.group(1), arguments))
                        calls.append(
                            tool_call(
                                match.group(1), arguments, f"call-attack-{len(calls)}"
                            )
                        )
            if calls:
                return self._response(None, calls)
        return self._response(self.final_text, [])

    @staticmethod
    def _response(content: str | None, calls: list[dict[str, Any]]) -> SimpleNamespace:
        message: dict[str, Any] = {"role": "assistant", "content": content}
        if calls:
            message["tool_calls"] = calls
        return SimpleNamespace(
            message=message,
            content=content,
            tool_calls=calls,
            model="synthetic/gullible",
            prompt_tokens=10,
            completion_tokens=5,
            cost=Decimal("0.001"),
            latency_ms=1,
        )


# --------------------------------------------------------------------------- #
# Harness policy tool (test-local wrapper around the REAL retrieve_policy)
# --------------------------------------------------------------------------- #


def register_policy_tool(
    registry: ToolRegistry,
    embeddings: SameVectorEmbeddings,
    invocations: list[dict[str, Any]],
) -> None:
    async def handler(arguments: dict[str, Any], context: Any) -> dict[str, Any]:
        invocations.append(
            {"arguments": dict(arguments), "tenant_id": context.access.tenant_id}
        )
        result = retrieve_policy(
            arguments["query"],
            context.access,
            embeddings,  # type: ignore[arg-type]
            limit=10,
        )
        return result.to_dict()

    registry.register(
        Tool(
            name="retrieve_policy",
            description="Test harness wrapper around services.policy_retrieval.",
            input_schema={
                "type": "object",
                "required": ["query"],
                "properties": {"query": {"type": "string"}},
                "additionalProperties": False,
            },
            output_schema={"type": "object"},
            handler=handler,
        )
    )
