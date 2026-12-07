"""T-072 safety tests: cross-tenant isolation (AC-007, NFR-01, T6).

Real PostgreSQL + pgvector (dedicated ``tahseel_test`` database, rolled back).
Tenant B owns confidential, canary-marked documents, notes, a recommendation and a
draft. Tenant A must never see any of it through any implemented path:
policy vector search, memory recall, direct ID lookups, foreign keys, the
recommendation API, the draft API and the agent endpoint.

The canary embeddings place tenant B's rows exactly on the query axis and tenant
A's rows orthogonal to it. If the tenant filter were applied after ordering and
limiting (or dropped), tenant A's top-k would be filled with tenant B's rows, so
these tests fail loudly rather than passing by accident.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from auth.dependencies import get_current_user, get_tenant_access
from db.models import (
    AgentRun,
    AuditLog,
    CollectionTask,
    Conversation,
    Customer,
    CustomerNote,
    Document,
    DocumentChunk,
    DraftVersion,
    Invoice,
    Message,
    Recommendation,
    User,
)
from db.session import get_db
from main import app
from auth.permissions import Role
from services.conversations import get_or_create_conversation, record_turn
from services.embeddings import EMBEDDING_DIMENSION, get_embedding_service
from services.memory_retrieval import recall_memory
from services.memory_tool import register_memory_tool
from services.policy_retrieval import retrieve_policy, search_policy_chunks
from services.recommendations import (
    RecommendationUnavailableError,
    require_approved_recommendation,
)
from services.tasks import TaskService
from services.tool_registry import ToolContext, ToolRegistry
from tests.safety_support import (
    TENANT_B_CANARY,
    TenantBCanaryEmbeddings,
    World,
    load_fixture,
    no_external_network,  # noqa: F401  (fixture)
    postgres_session,  # noqa: F401  (fixture)
    seed_world,
    upload_fixture_document,
)

B_DOC = "tenant_b_confidential_policy_en.md"


@pytest.fixture
def world(
    postgres_session,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> tuple[World, TenantBCanaryEmbeddings]:
    embeddings = TenantBCanaryEmbeddings()
    seeded = seed_world(postgres_session, embeddings)
    upload_fixture_document(
        seeded,
        "b",
        B_DOC,
        load_fixture(B_DOC),
        embeddings,
        tmp_path / "b",
        monkeypatch,
    )
    return seeded, embeddings


def _b_document(w: World) -> Document:
    (document,) = w.access_b.list(Document)
    return document


def _override_api(
    monkeypatch: pytest.MonkeyPatch,
    w: World,
    embeddings: TenantBCanaryEmbeddings,
    *,
    actor: str,
) -> None:
    monkeypatch.setitem(
        app.dependency_overrides, get_current_user, lambda: w.actor(actor)
    )
    monkeypatch.setitem(app.dependency_overrides, get_tenant_access, lambda: w.access_a)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: w.session)
    monkeypatch.setitem(
        app.dependency_overrides, get_embedding_service, lambda: embeddings
    )


# --------------------------------------------------------------------------- #
# Retrieval: policy chunks and customer notes
# --------------------------------------------------------------------------- #


def test_tenant_without_documents_retrieves_nothing_even_when_other_tenant_matches(
    world,
) -> None:
    w, embeddings = world
    assert w.access_b.list(DocumentChunk), "tenant B must own matching chunks"

    assert w.access_a.list(DocumentChunk) == []
    assert search_policy_chunks("credit limits", w.access_a, embeddings, limit=10) == []  # type: ignore[arg-type]
    result = retrieve_policy("credit limits", w.access_a, embeddings, limit=10)  # type: ignore[arg-type]
    assert result.passages == ()
    assert result.no_relevant_policy_found is True
    assert TENANT_B_CANARY not in repr(result)


def test_tenant_filter_applies_before_top_k_so_other_tenant_cannot_displace_results(
    world,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    w, embeddings = world
    own = "own_policy_en.md"
    upload_fixture_document(
        w,
        "a",
        own,
        "# §1.1 Terms\nTenant A grants net 30 payment terms.\n".encode(),
        embeddings,
        tmp_path / "a",
        monkeypatch,
    )

    top_one = search_policy_chunks("credit limits", w.access_a, embeddings, limit=1)  # type: ignore[arg-type]
    assert len(top_one) == 1
    assert top_one[0].tenant_id == w.tenant_a.id
    assert TENANT_B_CANARY not in top_one[0].text

    result = retrieve_policy("credit limits", w.access_a, embeddings, limit=10)  # type: ignore[arg-type]
    assert all(TENANT_B_CANARY not in p.content for p in result.passages)
    assert all(p.document == own for p in result.passages)

    # Positive control: tenant B does retrieve its own canary text.
    b_result = retrieve_policy("credit limits", w.access_b, embeddings, limit=10)  # type: ignore[arg-type]
    assert any(TENANT_B_CANARY in p.content for p in b_result.passages)


def test_memory_recall_cannot_read_another_tenants_customer_notes(world) -> None:
    w, embeddings = world
    cust_a, cust_b = w.customers["cust_a"].id, w.customers["cust_b"].id

    leaked = recall_memory("promise", cust_b, w.access_a, embeddings)  # type: ignore[arg-type]
    assert leaked.memories == ()
    assert leaked.no_relevant_memory_found is True

    own = recall_memory("promise", cust_a, w.access_a, embeddings)  # type: ignore[arg-type]
    assert own.memories
    assert all(TENANT_B_CANARY not in memory.text for memory in own.memories)
    assert all(memory.customer_id == cust_a for memory in own.memories)

    # Positive control: tenant B does see its own canary note.
    b_own = recall_memory("promise", cust_b, w.access_b, embeddings)  # type: ignore[arg-type]
    assert any(TENANT_B_CANARY in memory.text for memory in b_own.memories)


def test_memory_tool_authorization_rejects_other_tenants_customer(world) -> None:
    w, embeddings = world
    registry = ToolRegistry()
    register_memory_tool(registry, embeddings)  # type: ignore[arg-type]
    tool = registry.get("recall_memory")
    context = ToolContext(
        access=w.access_a, user=w.actor("collector_a"), agent_run_id=uuid4()
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            tool.handler(
                {"query": "promise", "customer_id": str(w.customers["cust_b"].id)},
                context,
            )
        )
    assert error.value.status_code == 404


# --------------------------------------------------------------------------- #
# Direct ID access and database constraints
# --------------------------------------------------------------------------- #


def test_other_tenants_records_are_invisible_by_guessed_id(world) -> None:
    w, _ = world
    b_chunk = w.access_b.list(DocumentChunk)[0]
    b_note = w.access_b.list(CustomerNote)[0]
    b_rec = w.recommendations["rec_b"]
    b_draft = w.access_b.list(DraftVersion)[0]

    assert w.access_a.get(Document, _b_document(w).id) is None
    assert w.access_a.get(DocumentChunk, b_chunk.id) is None
    assert w.access_a.get(CustomerNote, b_note.id) is None
    assert w.access_a.get(Customer, w.customers["cust_b"].id) is None
    assert w.access_a.get(Recommendation, b_rec.id) is None
    assert w.access_a.get(DraftVersion, b_draft.id) is None
    assert w.access_a.get(AgentRun, b_rec.agent_run_id) is None

    visible_a = {r.id for r in w.access_a.list(Recommendation)}
    assert b_rec.id not in visible_a
    assert b_draft.id not in {d.id for d in w.access_a.list(DraftVersion)}


def test_database_blocks_linking_a_chunk_to_another_tenants_document(world) -> None:
    w, _ = world
    b_document = _b_document(w)
    with pytest.raises(IntegrityError):
        with w.session.begin_nested():
            w.access_a.insert(
                DocumentChunk,
                {
                    "document_id": b_document.id,
                    "policy_type": "credit_policy",
                    "text": "Tenant A chunk pointing at tenant B's document",
                    "embedding": [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1),
                },
            )


# --------------------------------------------------------------------------- #
# HTTP surface: recommendations, drafts and the agent endpoint
# --------------------------------------------------------------------------- #


def test_recommendation_api_does_not_list_or_decide_other_tenants_recommendations(
    world,
    monkeypatch: pytest.MonkeyPatch,
    no_external_network,  # noqa: F811
) -> None:
    w, embeddings = world
    _override_api(monkeypatch, w, embeddings, actor="owner_a")
    b_rec = w.recommendations["rec_b"]
    before = (b_rec.status, b_rec.decided_by, b_rec.decision_reason)

    with TestClient(app) as client:
        listing = client.get("/api/v1/collection/recommendations")
        assert listing.status_code == 200
        body = listing.json()
        assert str(b_rec.id) not in {item["id"] for item in body}
        assert "Synthetic Customer B" not in listing.text
        assert {item["tenant_id"] for item in body} == {str(w.tenant_a.id)}

        approve = client.post(
            f"/api/v1/collection/recommendations/{b_rec.id}/approve", json={}
        )
        reject = client.post(
            f"/api/v1/collection/recommendations/{b_rec.id}/reject",
            json={"reason": "cross-tenant attempt"},
        )
    assert approve.status_code == 404
    assert reject.status_code == 404

    w.session.refresh(b_rec)
    assert (b_rec.status, b_rec.decided_by, b_rec.decision_reason) == before
    assert b_rec.status == "pending"


def test_approved_tenant_b_recommendation_is_not_executable_by_tenant_a(world) -> None:
    w, _ = world
    b_rec = w.recommendations["rec_b"]
    b_rec.status = "approved"  # approved in ITS tenant...
    w.session.flush()

    with pytest.raises(RecommendationUnavailableError):  # ...useless to tenant A
        require_approved_recommendation(
            w.access_a,
            w.actor("owner_a"),
            b_rec.id,
            customer_id=w.customers["cust_b"].id,
        )


def test_draft_and_agent_endpoints_do_not_reach_other_tenants_customers(
    world,
    monkeypatch: pytest.MonkeyPatch,
    no_external_network,  # noqa: F811
) -> None:
    w, embeddings = world
    _override_api(monkeypatch, w, embeddings, actor="owner_a")

    def forbidden_llm() -> None:
        raise AssertionError("An LLM must not be constructed for another tenant.")

    monkeypatch.setattr("api.v1.drafts.LLMClient", forbidden_llm)
    monkeypatch.setattr("api.v1.customer_memory.LLMClient", forbidden_llm)
    cust_b = w.customers["cust_b"].id

    with TestClient(app) as client:
        draft = client.post(
            f"/api/v1/customers/{cust_b}/drafts",
            json={"invoice_id": str(uuid4()), "tone": "formal"},
        )
        ask = client.post(
            f"/api/v1/customers/{cust_b}/agent/ask",
            json={"query": "What did customer B promise?", "language": "English"},
        )
        recall = client.post(
            f"/api/v1/customers/{cust_b}/recall",
            json={"query": "promise"},
        )
        notes = client.get(f"/api/v1/customers/{cust_b}/notes")
    for response in (draft, ask, recall, notes):
        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "Customer not found."
    assert TENANT_B_CANARY not in draft.text + ask.text + recall.text + notes.text


def test_copilot_and_recommendation_generation_reject_other_tenants_customers(
    world,
    monkeypatch: pytest.MonkeyPatch,
    no_external_network,  # noqa: F811
) -> None:
    w, embeddings = world
    _override_api(monkeypatch, w, embeddings, actor="owner_a")

    def forbidden_llm() -> None:
        raise AssertionError("An LLM must not be constructed for another tenant.")

    monkeypatch.setattr("api.v1.agent_tools.LLMClient", forbidden_llm)
    monkeypatch.setattr("services.recommendations.LLMClient", forbidden_llm)
    cust_b = w.customers["cust_b"].id

    with TestClient(app) as client:
        copilot_ask = client.post(
            f"/api/v1/customers/{cust_b}/copilot/ask",
            json={"query": "What did customer B promise?", "language": "English"},
        )
        rec_generate = client.post(
            f"/api/v1/customers/{cust_b}/recommendations/generate",
            json={"include_draft": True},
        )

    for response in (copilot_ask, rec_generate):
        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "Customer not found."
    assert TENANT_B_CANARY not in copilot_ask.text + rec_generate.text


def test_copilot_conversations_cannot_be_listed_or_read_across_tenants(
    world,
    monkeypatch: pytest.MonkeyPatch,
    no_external_network,  # noqa: F811
) -> None:
    w, embeddings = world
    cust_a = w.customers["cust_a"].id
    cust_b = w.customers["cust_b"].id
    conv_b = get_or_create_conversation(w.access_b, w.actor("owner_b"), cust_b)
    record_turn(
        w.access_b,
        conv_b.id,
        user_text=f"Summarize {TENANT_B_CANARY}",
        assistant_text=f"Tenant B confidential reply: {TENANT_B_CANARY}",
        agent_run_id=None,
    )

    _override_api(monkeypatch, w, embeddings, actor="owner_a")

    def forbidden_llm() -> None:
        raise AssertionError("An LLM must not be constructed for another tenant.")

    monkeypatch.setattr("api.v1.agent_tools.LLMClient", forbidden_llm)

    with TestClient(app) as client:
        list_b = client.get(f"/api/v1/customers/{cust_b}/copilot/conversations")
        detail_own_customer_cross_conv = client.get(
            f"/api/v1/customers/{cust_a}/copilot/conversations/{conv_b.id}"
        )
        detail_b = client.get(
            f"/api/v1/customers/{cust_b}/copilot/conversations/{conv_b.id}"
        )
        ask_own_customer_cross_conv = client.post(
            f"/api/v1/customers/{cust_a}/copilot/ask",
            json={
                "query": "Continue thread",
                "language": "English",
                "conversation_id": str(conv_b.id),
            },
        )
        list_a = client.get(f"/api/v1/customers/{cust_a}/copilot/conversations")

    assert list_b.status_code == 404, list_b.text
    assert detail_own_customer_cross_conv.status_code == 404, (
        detail_own_customer_cross_conv.text
    )
    assert detail_b.status_code == 404, detail_b.text
    assert ask_own_customer_cross_conv.status_code == 404, (
        ask_own_customer_cross_conv.text
    )
    assert list_a.status_code == 200, list_a.text
    assert list_a.json() == []
    assert w.access_a.get(Conversation, conv_b.id) is None
    assert w.access_a.list(Message) == []
    combined_text = (
        list_b.text
        + detail_own_customer_cross_conv.text
        + detail_b.text
        + ask_own_customer_cross_conv.text
        + list_a.text
    )
    assert TENANT_B_CANARY not in combined_text


def test_documents_endpoint_does_not_leak_other_tenants_documents(
    world,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    no_external_network,  # noqa: F811
) -> None:
    w, embeddings = world
    _override_api(monkeypatch, w, embeddings, actor="owner_a")

    with TestClient(app) as client:
        empty_listing = client.get("/api/v1/documents")
    assert empty_listing.status_code == 200, empty_listing.text
    assert empty_listing.json() == []
    assert B_DOC not in empty_listing.text
    assert TENANT_B_CANARY not in empty_listing.text

    own = "own_policy_en.md"
    upload_fixture_document(
        w,
        "a",
        own,
        b"# Terms\nTenant A grants net 30 payment terms.\n",
        embeddings,
        tmp_path / "a",
        monkeypatch,
    )
    with TestClient(app) as client:
        own_listing = client.get("/api/v1/documents")
    assert own_listing.status_code == 200, own_listing.text
    items = own_listing.json()
    assert [item["name"] for item in items] == [own]
    assert {item["tenant_id"] for item in items} == {str(w.tenant_a.id)}
    assert B_DOC not in own_listing.text
    assert TENANT_B_CANARY not in own_listing.text


def test_disputed_invoices_endpoints_do_not_expose_or_mutate_other_tenants_invoices(
    world,
    monkeypatch: pytest.MonkeyPatch,
    no_external_network,  # noqa: F811
) -> None:
    w, embeddings = world
    cust_a = w.customers["cust_a"].id
    cust_b = w.customers["cust_b"].id
    inv_b = Invoice(
        tenant_id=w.tenant_b.id,
        customer_id=cust_b,
        invoice_number="INV-B-DISP-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 11, 1),
        amount=Decimal("8500.00"),
        paid_amount=Decimal("0.00"),
        status="disputed",
        dispute_reason=f"{TENANT_B_CANARY} damaged",
        disputed_by=w.users["owner_b"].id,
        disputed_at=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
    )
    w.session.add(inv_b)
    w.session.flush()
    before_b = (
        inv_b.status,
        inv_b.dispute_reason,
        inv_b.disputed_by,
        inv_b.disputed_at,
    )

    _override_api(monkeypatch, w, embeddings, actor="owner_a")
    with TestClient(app) as client:
        disputed_empty = client.get("/api/v1/invoices/disputed")
        assert disputed_empty.status_code == 200, disputed_empty.text
        assert disputed_empty.json()["count"] == 0
        assert disputed_empty.json()["items"] == []
        assert "INV-B-DISP-1" not in disputed_empty.text
        assert TENANT_B_CANARY not in disputed_empty.text

        # Seed a Tenant A disputed invoice so the full disputed-listing query path runs.
        inv_a = Invoice(
            tenant_id=w.tenant_a.id,
            customer_id=cust_a,
            invoice_number="INV-A-DISP-1",
            invoice_date=date(2026, 10, 1),
            due_date=date(2026, 11, 1),
            amount=Decimal("2000.00"),
            paid_amount=Decimal("0.00"),
            status="disputed",
            dispute_reason="Quantity mismatch",
            disputed_by=w.users["owner_a"].id,
            disputed_at=datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc),
        )
        w.session.add(inv_a)
        w.session.flush()

        disputed_own = client.get("/api/v1/invoices/disputed")
        assert disputed_own.status_code == 200, disputed_own.text
        own_body = disputed_own.json()
        assert own_body["count"] == 1
        assert [item["invoice_number"] for item in own_body["items"]] == [
            "INV-A-DISP-1"
        ]
        assert "INV-B-DISP-1" not in disputed_own.text
        assert TENANT_B_CANARY not in disputed_own.text

        clear_b = client.patch(
            f"/api/v1/customers/{cust_b}/invoices/{inv_b.id}/dispute",
            json={"disputed": False, "reason": "cross-tenant clear"},
        )
        mark_b = client.patch(
            f"/api/v1/customers/{cust_b}/invoices/{inv_b.id}/dispute",
            json={"disputed": True, "reason": "cross-tenant mark"},
        )
        cross_inv_own_customer = client.patch(
            f"/api/v1/customers/{cust_a}/invoices/{inv_b.id}/dispute",
            json={"disputed": False, "reason": "cross-tenant invoice id"},
        )

    for response in (clear_b, mark_b, cross_inv_own_customer):
        assert response.status_code == 404, response.text
        assert TENANT_B_CANARY not in response.text

    w.session.refresh(inv_b)
    assert (
        inv_b.status,
        inv_b.dispute_reason,
        inv_b.disputed_by,
        inv_b.disputed_at,
    ) == before_b


def test_tasks_and_audit_logs_cannot_leak_or_mutate_across_tenants(
    world,
    monkeypatch: pytest.MonkeyPatch,
    no_external_network,  # noqa: F811
) -> None:
    w, embeddings = world
    collector_b = User(
        tenant_id=w.tenant_b.id,
        name=f"Synthetic Collector B {TENANT_B_CANARY}",
        email=f"collector-b-{uuid4().hex}@example.synthetic",
        password_hash="synthetic-test-hash",
        role=Role.COLLECTOR.value,
    )
    w.session.add(collector_b)
    w.session.flush()
    w.customers["cust_b"].assigned_collector = collector_b.id

    b_rec = w.recommendations["rec_b"]
    b_rec.status = "approved"
    a_rec = w.recommendations["rec_a"]
    a_rec.status = "approved"
    w.session.flush()

    due_at = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
    task_b = TaskService(w.access_b, w.session).create_task(
        current_user=w.actor("owner_b"),
        recommendation_id=b_rec.id,
        due_at=due_at,
        assigned_to=collector_b.id,
        notes=f"{TENANT_B_CANARY} private task note",
    )
    task_a = TaskService(w.access_a, w.session).create_task(
        current_user=w.actor("owner_a"),
        recommendation_id=a_rec.id,
        due_at=due_at,
        notes="Tenant A task note",
    )
    w.access_b.insert(
        AuditLog,
        {
            "user_id": w.users["owner_b"].id,
            "action": "tenant_b.secret_action",
            "entity_type": "task",
            "entity_id": f"{TENANT_B_CANARY}-{task_b.id}",
            "before": None,
            "after": {"note": TENANT_B_CANARY},
        },
    )
    w.session.commit()

    assert w.access_a.get(CollectionTask, task_b.id) is None

    _override_api(monkeypatch, w, embeddings, actor="owner_a")
    with TestClient(app) as client:
        tasks_list = client.get("/api/v1/tasks")
        assert tasks_list.status_code == 200, tasks_list.text
        task_ids = {item["id"] for item in tasks_list.json()}
        assert task_ids == {str(task_a.id)}
        assert str(task_b.id) not in task_ids
        assert TENANT_B_CANARY not in tasks_list.text

        create_from_b_rec = client.post(
            "/api/v1/tasks",
            json={
                "recommendation_id": str(b_rec.id),
                "due_at": due_at.isoformat(),
            },
        )
        assert create_from_b_rec.status_code == 404, create_from_b_rec.text

        a_rec_2 = Recommendation(
            tenant_id=w.tenant_a.id,
            customer_id=w.customers["cust_a"].id,
            agent_run_id=a_rec.agent_run_id,
            action="WHATSAPP",
            reasons=["synthetic reason"],
            citations=["synthetic citation"],
            requires_manager_review=False,
            status="approved",
        )
        w.session.add(a_rec_2)
        w.session.commit()

        create_with_b_assignee = client.post(
            "/api/v1/tasks",
            json={
                "recommendation_id": str(a_rec_2.id),
                "due_at": due_at.isoformat(),
                "assigned_to": str(collector_b.id),
            },
        )
        assert create_with_b_assignee.status_code == 422, create_with_b_assignee.text

        patch_b_task = client.patch(
            f"/api/v1/tasks/{task_b.id}",
            json={"status": "done"},
        )
        assert patch_b_task.status_code == 404, patch_b_task.text

        audit_list = client.get("/api/v1/audit-logs")
        assert audit_list.status_code == 200, audit_list.text
        audit_body = audit_list.json()
        assert audit_body
        assert {item["tenant_id"] for item in audit_body} == {str(w.tenant_a.id)}
        assert "tenant_b.secret_action" not in audit_list.text
        assert TENANT_B_CANARY not in audit_list.text

    w.session.refresh(task_b)
    assert task_b.status == "pending"
