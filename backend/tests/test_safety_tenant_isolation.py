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
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from auth.dependencies import get_current_user, get_tenant_access
from db.models import (
    AgentRun,
    Customer,
    CustomerNote,
    DocumentChunk,
    DraftVersion,
    Document,
    Recommendation,
)
from db.session import get_db
from main import app
from services.embeddings import EMBEDDING_DIMENSION, get_embedding_service
from services.memory_retrieval import recall_memory
from services.memory_tool import register_memory_tool
from services.policy_retrieval import retrieve_policy, search_policy_chunks
from services.recommendations import (
    RecommendationUnavailableError,
    require_approved_recommendation,
)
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
