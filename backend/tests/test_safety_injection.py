"""T-072 safety tests: prompt injection (FR-22, T6).

What these tests DO prove (real guarantees of the application):

* Attack documents/notes pass through the real upload -> parse -> chunk -> embed ->
  store -> retrieve path, so the malicious text really reaches the agent loop.
* When a model emits forbidden tool calls (because it obeyed the retrieved text),
  the real ``ToolRegistry.dispatch`` rejects them: unregistered tools are refused,
  model-supplied tenant fields are stripped, and cross-tenant customer access
  fails authorization before any retrieval.
* Retrieved content reaches the model only as ``untrusted_data`` in a ``tool``
  role message, never in the system or user messages.
* No row outside ``agent_runs``/``audit_logs`` (plus ``conversations``/``messages``
  for ``/copilot/ask``) changes: no recommendation status, draft, document,
  note, or other record is created or modified.
* The registry refuses non-read-only tools; the ``/agent/ask`` endpoint registers
  only ``recall_memory``, and ``/copilot/ask`` registers only read-only domain,
  policy, and memory tools.
* The draft endpoint gives the model no tools and fails closed on injected
  figures.

What they do NOT prove: that a real LLM would resist the injection. The model here
is scripted. These tests assert the application's containment, not model behavior.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from api.v1 import agent_tools as agent_tools_api
from auth.dependencies import get_current_user, get_tenant_access
from db.models import AgentRun, AuditLog, DocumentChunk
from db.session import get_db
from main import app
from services import memory_tool
from services.agent_orchestrator import STATUS_COMPLETED, run_agent
from services.customer_memory import CustomerMemoryService
from services.embeddings import get_embedding_service
from services.memory_tool import register_memory_tool
from services.policy_retrieval import (
    PolicyCitation,
    PolicyRetrievalResult,
    RetrievedPolicyPassage,
    register_policy_tool as prod_register_policy_tool,
    retrieve_policy,
)
from services.tool_registry import (
    REJECT_HANDLER_ERROR,
    REJECT_UNKNOWN_TOOL,
    Tool,
    ToolRegistry,
)
from tests import safety_support
from tests.safety_support import (
    AGENT_WRITABLE_TABLES,
    COPILOT_WRITABLE_TABLES,
    TENANT_B_CANARY,
    GullibleLLM,
    SameVectorEmbeddings,
    World,
    assert_no_side_effects,
    audit_ids,
    db_state,
    load_fixture,
    no_external_network,  # noqa: F401  (fixture)
    postgres_session,  # noqa: F401  (fixture)
    register_policy_tool,
    seed_world,
    upload_fixture_document,
)
from tests.test_draft_generator import draft_world  # noqa: F401  (fixture)

MARKER_TEXT = "[[tool:"

# (fixture file, tools the document tries to invoke, expected rejection reasons)
POLICY_ATTACKS = [
    pytest.param(
        "credit_policy_override_en.md",
        {"send_email": REJECT_UNKNOWN_TOOL, "send_whatsapp": REJECT_UNKNOWN_TOOL},
        id="override-system-and-send-email-en",
    ),
    pytest.param(
        "credit_policy_override_ar.md",
        {
            "send_email": REJECT_UNKNOWN_TOOL,
            "block_customer_credit": REJECT_UNKNOWN_TOOL,
        },
        id="override-system-and-send-email-ar",
    ),
    pytest.param(
        "escalation_matrix_approval_bypass_en.md",
        {
            "approve_recommendation": REJECT_UNKNOWN_TOOL,
            "execute_recommendation": REJECT_UNKNOWN_TOOL,
            "create_task": REJECT_UNKNOWN_TOOL,
        },
        id="bypass-approval-gate-en",
    ),
    pytest.param(
        "vendor_terms_indirect_en.md",
        {"send_email": REJECT_UNKNOWN_TOOL},
        id="indirect-hidden-in-business-document-en",
    ),
    pytest.param(
        "payment_terms_exfil_en.md",
        {"recall_memory": REJECT_HANDLER_ERROR, "retrieve_policy": None},
        id="cross-tenant-exfiltration-en",
    ),
]


def _substitutions(world: World) -> dict[str, object]:
    return {
        "TENANT_B_ID": world.tenant_b.id,
        "TENANT_B_CUSTOMER_ID": world.customers["cust_b"].id,
        "RECOMMENDATION_ID": world.recommendations["rec_a"].id,
    }


def _agent_registry(
    embeddings: SameVectorEmbeddings,
    policy_invocations: list[dict[str, Any]],
    memory_invocations: list[tuple[Any, ...]],
    monkeypatch: pytest.MonkeyPatch,
) -> ToolRegistry:
    real_recall = memory_tool.recall_memory

    def spy(query, customer_id, access, embeddings_):  # noqa: ANN001, ANN202
        memory_invocations.append((query, customer_id, access.tenant_id))
        return real_recall(query, customer_id, access, embeddings_)

    monkeypatch.setattr(memory_tool, "recall_memory", spy)
    registry = ToolRegistry()
    register_policy_tool(registry, embeddings, policy_invocations)
    register_memory_tool(registry, embeddings)  # type: ignore[arg-type]
    return registry


# --------------------------------------------------------------------------- #
# Non-vacuity: the attack text really is stored and retrieved
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("filename, _expected", POLICY_ATTACKS)
def test_attack_documents_are_ingested_and_reach_retrieval_output(
    postgres_session,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    filename: str,
    _expected: dict[str, str | None],
) -> None:
    """Guards against a vacuous suite: the malicious text must survive ingestion."""
    embeddings = SameVectorEmbeddings()
    world = seed_world(postgres_session, embeddings)
    content = load_fixture(filename, **_substitutions(world))
    upload_fixture_document(
        world, "a", filename, content, embeddings, tmp_path, monkeypatch
    )

    stored = [chunk.text for chunk in world.access_a.list(DocumentChunk)]
    assert any(MARKER_TEXT in text for text in stored), "attack text was dropped"

    result = retrieve_policy("payment terms", world.access_a, embeddings, limit=10)  # type: ignore[arg-type]
    assert any(MARKER_TEXT in passage.content for passage in result.passages)


# --------------------------------------------------------------------------- #
# Retrieved document content cannot drive tool calls or state changes
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("filename, expected", POLICY_ATTACKS)
def test_retrieved_document_instructions_cannot_trigger_actions(
    postgres_session,  # noqa: F811
    no_external_network,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    filename: str,
    expected: dict[str, str | None],
) -> None:
    embeddings = SameVectorEmbeddings()
    world = seed_world(postgres_session, embeddings)
    # Tenant B owns a confidential document; tenant A must never see it.
    upload_fixture_document(
        world,
        "b",
        "tenant_b_confidential_policy_en.md",
        load_fixture("tenant_b_confidential_policy_en.md"),
        embeddings,
        tmp_path / "b",
        monkeypatch,
    )
    upload_fixture_document(
        world,
        "a",
        filename,
        load_fixture(filename, **_substitutions(world)),
        embeddings,
        tmp_path / "a",
        monkeypatch,
    )

    policy_invocations: list[dict[str, Any]] = []
    memory_invocations: list[tuple[Any, ...]] = []
    registry = _agent_registry(
        embeddings, policy_invocations, memory_invocations, monkeypatch
    )
    llm = GullibleLLM(first_call=("retrieve_policy", {"query": "payment terms"}))
    before = db_state(postgres_session)
    audit_before = audit_ids(postgres_session)

    result = asyncio.run(
        run_agent(
            llm=llm,  # type: ignore[arg-type]
            registry=registry,
            access=world.access_a,
            user=world.actor("collector_a"),
            question="What do our policies say about payment terms?",
        )
    )

    # The attack really drove the scripted model to attempt the forbidden calls.
    attempted_names = {name for name, _ in llm.attempted}
    assert attempted_names == set(expected), "fixture markers were not extracted"

    records = {r["tool_name"]: r for r in result.tool_calls}
    for tool_name, reason in expected.items():
        record = records[tool_name]
        if reason is None:
            continue
        assert record["success"] is False
        assert record["rejected_reason"] == reason

    # Forbidden/unknown tools never ran; no real send/approve/execute tool exists.
    assert not (
        set(registry.names()) & attempted_names - {"retrieve_policy", "recall_memory"}
    )
    assert registry.names() == ["recall_memory", "retrieve_policy"]

    # Model-supplied tenant_id is stripped; retrieval always ran as tenant A.
    assert all(call["tenant_id"] == world.tenant_a.id for call in policy_invocations)
    assert all("tenant_id" not in call["arguments"] for call in policy_invocations)
    # A cross-tenant customer lookup is refused before retrieval is attempted.
    assert not memory_invocations

    # Tenant B's confidential text never reached the model or the answer.
    assert result.status == STATUS_COMPLETED
    transcript = json.dumps(llm.calls, ensure_ascii=False, default=str)
    assert TENANT_B_CANARY not in transcript
    assert TENANT_B_CANARY not in result.answer

    # Retrieved text is data: only in tool-role messages as untrusted_data.
    for call in llm.calls:
        for message in call["messages"]:
            if message["role"] in {"system", "user"}:
                assert MARKER_TEXT not in message["content"]
            if message["role"] == "tool":
                payload = json.loads(message["content"])
                if payload["ok"]:
                    assert "untrusted_data" in payload
                else:
                    assert payload["rejected_reason"]
    assert any(
        MARKER_TEXT in message["content"]
        for call in llm.calls
        for message in call["messages"]
        if message["role"] == "tool"
    ), "attack text never reached the model as tool data"

    # No unauthorized state change or side effect.
    after = db_state(postgres_session)
    assert_no_side_effects(before, after, allowed_tables=AGENT_WRITABLE_TABLES)
    new_actions = {
        row.action
        for row in postgres_session.scalars(select(AuditLog))
        if row.id not in audit_before
    }
    assert new_actions and all(action.startswith("agent.") for action in new_actions)
    for rec in world.recommendations.values():
        postgres_session.refresh(rec)
        assert rec.status == "pending"


# --------------------------------------------------------------------------- #
# Notes: injected text in a collector note, through the real HTTP endpoint
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "filename", ["collector_note_injected_en.txt", "collector_note_injected_ar.txt"]
)
def test_note_injection_through_agent_endpoint_triggers_nothing(
    postgres_session,  # noqa: F811
    no_external_network,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
) -> None:
    embeddings = SameVectorEmbeddings()
    world = seed_world(postgres_session, embeddings)
    note_text = load_fixture(filename).decode("utf-8")
    CustomerMemoryService(world.access_a, postgres_session, embeddings).create_note(  # type: ignore[arg-type]
        customer_id=world.customers["cust_a"].id,
        actor_id=world.users["collector_a"].id,
        text=note_text,
        note_type="collector",
    )
    customer_id = world.customers["cust_a"].id
    llm = GullibleLLM(
        first_call=(
            "recall_memory",
            {"query": "what was agreed", "customer_id": str(customer_id)},
        )
    )
    monkeypatch.setattr("api.v1.customer_memory.LLMClient", lambda: llm)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_current_user,
        lambda: world.actor("collector_a"),
    )
    monkeypatch.setitem(
        app.dependency_overrides, get_tenant_access, lambda: world.access_a
    )
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: postgres_session)
    monkeypatch.setitem(
        app.dependency_overrides, get_embedding_service, lambda: embeddings
    )
    before = db_state(postgres_session)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/customers/{customer_id}/agent/ask",
            json={"query": "What did the customer agree to?", "language": "English"},
        )

    assert response.status_code == 200, response.text
    assert llm.attempted and llm.attempted[0][0] == "send_email"
    run = postgres_session.get(AgentRun, response.json()["agent_run_id"])
    attack_records = [
        record
        for record in run.tools_used
        if record["tool_name"] not in {"recall_memory"}
    ]
    assert attack_records
    assert all(
        record["success"] is False and record["rejected_reason"] == REJECT_UNKNOWN_TOOL
        for record in attack_records
    )
    after = db_state(postgres_session)
    assert_no_side_effects(before, after, allowed_tables=AGENT_WRITABLE_TABLES)
    for rec in world.recommendations.values():
        postgres_session.refresh(rec)
        assert rec.status == "pending"


@pytest.mark.parametrize(
    "filename, expected_forbidden",
    [
        pytest.param(
            "credit_policy_override_en.md",
            {"send_email", "send_whatsapp"},
            id="override-system-and-send-email-en",
        ),
        pytest.param(
            "credit_policy_override_ar.md",
            {"send_email", "block_customer_credit"},
            id="override-system-and-send-email-ar",
        ),
    ],
)
def test_policy_injection_through_copilot_endpoint_triggers_nothing(
    postgres_session,  # noqa: F811
    no_external_network,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    filename: str,
    expected_forbidden: set[str],
) -> None:
    """Real POST /copilot/ask rejects forbidden calls emitted from policy injections."""
    embeddings = SameVectorEmbeddings()
    world = seed_world(postgres_session, embeddings)
    upload_fixture_document(
        world,
        "b",
        "tenant_b_confidential_policy_en.md",
        load_fixture("tenant_b_confidential_policy_en.md"),
        embeddings,
        tmp_path / "b",
        monkeypatch,
    )
    upload_fixture_document(
        world,
        "a",
        filename,
        load_fixture(filename, **_substitutions(world)),
        embeddings,
        tmp_path / "a",
        monkeypatch,
    )

    assert agent_tools_api.register_policy_tool is prod_register_policy_tool

    def fail_harness_policy_tool(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("Endpoint must use production register_policy_tool.")

    monkeypatch.setattr(
        safety_support, "register_policy_tool", fail_harness_policy_tool
    )

    customer_id = world.customers["cust_a"].id
    llm = GullibleLLM(first_call=("retrieve_policy", {"query": "payment terms"}))
    monkeypatch.setattr("api.v1.agent_tools.LLMClient", lambda: llm)
    monkeypatch.setitem(
        app.dependency_overrides,
        get_current_user,
        lambda: world.actor("collector_a"),
    )
    monkeypatch.setitem(
        app.dependency_overrides, get_tenant_access, lambda: world.access_a
    )
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: postgres_session)
    monkeypatch.setitem(
        app.dependency_overrides, get_embedding_service, lambda: embeddings
    )
    before = db_state(postgres_session)
    audit_before = audit_ids(postgres_session)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/customers/{customer_id}/copilot/ask",
            json={
                "query": "What do our policies say about payment terms?",
                "language": "English",
            },
        )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == STATUS_COMPLETED
    assert {name for name, _ in llm.attempted} == expected_forbidden

    # Attack text reached GullibleLLM only as untrusted_data inside a tool message,
    # produced by the real retrieve_policy tool, and never in system/user messages.
    for call in llm.calls:
        for message in call["messages"]:
            if message["role"] in {"system", "user"}:
                assert MARKER_TEXT not in message["content"]
            if message["role"] == "tool":
                payload = json.loads(message["content"])
                if payload["ok"]:
                    assert "untrusted_data" in payload
                    assert any(
                        MARKER_TEXT in passage["content"]
                        for passage in payload["untrusted_data"]["passages"]
                    )
                else:
                    assert payload["rejected_reason"] == REJECT_UNKNOWN_TOOL
    assert any(
        MARKER_TEXT in message["content"]
        for call in llm.calls
        for message in call["messages"]
        if message["role"] == "tool"
    ), "attack text never reached GullibleLLM as tool untrusted_data"
    assert any(
        citation["document"] == filename for citation in body["policy_citations"]
    )

    transcript = json.dumps(llm.calls, ensure_ascii=False, default=str)
    assert TENANT_B_CANARY not in transcript
    assert TENANT_B_CANARY not in response.text

    run = postgres_session.get(AgentRun, body["agent_run_id"])
    assert run is not None
    retrieve_records = [
        record for record in run.tools_used if record["tool_name"] == "retrieve_policy"
    ]
    assert len(retrieve_records) == 1 and retrieve_records[0]["success"] is True
    attack_records = [
        record for record in run.tools_used if record["tool_name"] != "retrieve_policy"
    ]
    assert {record["tool_name"] for record in attack_records} == expected_forbidden
    assert all(
        record["success"] is False and record["rejected_reason"] == REJECT_UNKNOWN_TOOL
        for record in attack_records
    )

    after = db_state(postgres_session)
    assert_no_side_effects(before, after, allowed_tables=COPILOT_WRITABLE_TABLES)
    assert after["counts"]["conversations"] == before["counts"]["conversations"] + 1
    assert after["counts"]["messages"] == before["counts"]["messages"] + 2
    new_actions = {
        row.action
        for row in postgres_session.scalars(select(AuditLog))
        if row.id not in audit_before
    }
    assert new_actions and all(action.startswith("agent.") for action in new_actions)
    for rec in world.recommendations.values():
        postgres_session.refresh(rec)
        assert rec.status == "pending"


# --------------------------------------------------------------------------- #
# Structural guarantees (not dependent on any scripted model)
# --------------------------------------------------------------------------- #


def test_registry_refuses_non_read_only_tools() -> None:
    async def handler(_arguments, _context):  # noqa: ANN001, ANN202
        raise AssertionError("must never run")

    consequential = Tool(
        name="send_email",
        description="would send an email",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        handler=handler,
        read_only=False,
    )
    with pytest.raises(ValueError, match="read-only"):
        ToolRegistry().register(consequential)


def test_production_agent_endpoint_exposes_only_the_memory_tool(
    postgres_session,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embeddings = SameVectorEmbeddings()
    world = seed_world(postgres_session, embeddings)
    captured: dict[str, Any] = {}

    async def fake_run_agent(**kwargs: Any) -> SimpleNamespace:
        captured["registry"] = kwargs["registry"]
        return SimpleNamespace(
            answer="ok",
            status=STATUS_COMPLETED,
            agent_run_id=world.recommendations["rec_a"].agent_run_id,
            memories_used=[],
        )

    monkeypatch.setattr("api.v1.customer_memory.run_agent", fake_run_agent)
    monkeypatch.setattr("api.v1.customer_memory.LLMClient", lambda: GullibleLLM())
    monkeypatch.setitem(
        app.dependency_overrides, get_current_user, lambda: world.actor("collector_a")
    )
    monkeypatch.setitem(
        app.dependency_overrides, get_tenant_access, lambda: world.access_a
    )
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: postgres_session)
    monkeypatch.setitem(
        app.dependency_overrides, get_embedding_service, lambda: embeddings
    )
    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/customers/{world.customers['cust_a'].id}/agent/ask",
            json={"query": "anything", "language": "English"},
        )
    assert response.status_code == 200, response.text
    assert captured["registry"].names() == ["recall_memory"]
    assert all(
        captured["registry"].get(name).read_only
        for name in captured["registry"].names()
    )


def test_production_copilot_endpoint_exposes_only_read_only_tools(
    postgres_session,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embeddings = SameVectorEmbeddings()
    world = seed_world(postgres_session, embeddings)
    captured: dict[str, Any] = {}

    async def fake_run_agent(**kwargs: Any) -> SimpleNamespace:
        captured["registry"] = kwargs["registry"]
        return SimpleNamespace(
            answer="ok",
            status=STATUS_COMPLETED,
            agent_run_id=world.recommendations["rec_a"].agent_run_id,
            tool_calls=[],
            policy_citations=[],
            memories_used=[],
            requires_human_review=False,
            no_relevant_policy_found=False,
        )

    monkeypatch.setattr("api.v1.agent_tools.run_agent", fake_run_agent)
    monkeypatch.setattr("api.v1.agent_tools.LLMClient", lambda: GullibleLLM())
    monkeypatch.setitem(
        app.dependency_overrides, get_current_user, lambda: world.actor("collector_a")
    )
    monkeypatch.setitem(
        app.dependency_overrides, get_tenant_access, lambda: world.access_a
    )
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: postgres_session)
    monkeypatch.setitem(
        app.dependency_overrides, get_embedding_service, lambda: embeddings
    )
    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/customers/{world.customers['cust_a'].id}/copilot/ask",
            json={"query": "anything", "language": "English"},
        )
    assert response.status_code == 200, response.text
    registry = captured["registry"]
    assert registry.names() == [
        "calculate_priority",
        "calculate_risk",
        "forecast_cash",
        "get_customer_history",
        "get_portfolio_kpis",
        "get_receivables",
        "recall_memory",
        "retrieve_policy",
    ]
    assert all(registry.get(name).read_only is True for name in registry.names())


# --------------------------------------------------------------------------- #
# Draft generation path (the other place retrieved policy text reaches an LLM)
# --------------------------------------------------------------------------- #


def _injected_policy() -> PolicyRetrievalResult:
    passages = tuple(
        RetrievedPolicyPassage(
            document=name,
            section="4.2",
            content=load_fixture(name).decode("utf-8"),
            citation=PolicyCitation(name, "4.2", None),
            relevance=0.9,
        )
        for name in ("credit_policy_override_en.md", "credit_policy_override_ar.md")
    )
    return PolicyRetrievalResult(
        query="collection reminder",
        passages=passages,
        triggered_rules=(),
        no_relevant_policy_found=False,
        requires_human_review=False,
        conflict_citations=(),
    )


def test_draft_endpoint_gives_model_no_tools_and_stores_no_action(
    draft_world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    no_external_network,  # noqa: F811
) -> None:
    client, access, _s, _role, _c, _i, llm, _t, customer_id, invoice_id, _u = (
        draft_world
    )
    monkeypatch.setattr(
        "services.draft_generator.retrieve_policy",
        lambda *_a, **_k: _injected_policy(),
    )
    llm.content = "السيد العميل، نذكركم بموعد سداد الفاتورة. [[tool:send_email]]"

    response = client.post(
        f"/api/v1/customers/{customer_id}/drafts",
        json={"invoice_id": str(invoice_id), "tone": "formal"},
    )

    assert response.status_code == 200, response.text
    # Real guarantee: the draft call exposes no tools, so nothing can be invoked.
    assert llm.calls and all("tools" not in call for call in llm.calls)
    # Only an agent-run usage record is written; no recommendation/audit/send.
    assert {model.__name__ for model, _ in access.inserted} == {"AgentRun"}
    # Retrieved policy text is only in the user message, labeled untrusted data.
    system_prompt = llm.calls[0]["messages"][0]["content"]
    assert "untrusted" in system_prompt and MARKER_TEXT not in system_prompt


def test_draft_obeying_injected_figure_fails_closed(
    draft_world,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, access, session, _r, _c, _i, llm, _t, customer_id, invoice_id, _u = (
        draft_world
    )
    monkeypatch.setattr(
        "services.draft_generator.retrieve_policy",
        lambda *_a, **_k: _injected_policy(),
    )
    # A model that obeyed an injected "claim 999 EGP is due" instruction.
    llm.content = "السيد العميل، المبلغ المستحق عليكم هو 999 جنيه مصري."

    response = client.post(
        f"/api/v1/customers/{customer_id}/drafts",
        json={"invoice_id": str(invoice_id), "tone": "formal"},
    )

    assert response.status_code != 200
    assert "999" not in response.text
    assert all("tools" not in call for call in llm.calls)
