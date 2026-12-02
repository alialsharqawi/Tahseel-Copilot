from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from services import memory_tool
from services.memory_tool import register_memory_tool
from services.tool_registry import ToolContext, ToolRegistry


def test_memory_tool_uses_authorized_customer_and_trusted_tenant_access(monkeypatch):
    tenant_id = uuid4()
    customer_id = uuid4()
    user = SimpleNamespace(id=uuid4(), tenant_id=tenant_id)
    access = SimpleNamespace(tenant_id=tenant_id)
    context = ToolContext(access=access, user=user, agent_run_id=uuid4())
    embedding_service = object()
    seen: list[tuple] = []

    def authorize(actual_access, actual_user, actual_customer):
        seen.append((actual_access, actual_user, actual_customer))
        assert actual_access is access
        assert actual_user is user
        assert actual_customer == customer_id

    def recall(query, actual_customer, actual_access, embeddings):
        assert query == "ماذا اتفقنا؟"
        assert actual_customer == customer_id
        assert actual_access is access
        assert embeddings is embedding_service
        return SimpleNamespace(
            to_dict=lambda: {"memories": [], "no_relevant_memory_found": True}
        )

    monkeypatch.setattr(memory_tool, "get_accessible_customer", authorize)
    monkeypatch.setattr(memory_tool, "recall_memory", recall)
    registry = ToolRegistry()
    register_memory_tool(registry, embedding_service, allowed_customer_id=customer_id)
    tool = registry.get("recall_memory")
    assert tool is not None

    result = asyncio.run(
        tool.handler(
            {"query": "ماذا اتفقنا؟", "customer_id": str(customer_id)}, context
        )
    )

    assert result["no_relevant_memory_found"] is True
    assert len(seen) == 1


def test_memory_tool_rejects_other_customer_before_retrieval(monkeypatch):
    allowed_id = uuid4()
    context = ToolContext(
        access=SimpleNamespace(tenant_id=uuid4()),
        user=SimpleNamespace(id=uuid4(), tenant_id=uuid4()),
        agent_run_id=uuid4(),
    )
    monkeypatch.setattr(
        memory_tool,
        "get_accessible_customer",
        lambda *_args: pytest.fail("must reject before authorization or retrieval"),
    )
    registry = ToolRegistry()
    register_memory_tool(registry, object(), allowed_customer_id=allowed_id)
    tool = registry.get("recall_memory")
    assert tool is not None

    with pytest.raises(ValueError, match="limited to the requested customer"):
        asyncio.run(
            tool.handler(
                {"query": "What was agreed?", "customer_id": str(uuid4())}, context
            )
        )


def test_memory_tool_rejects_invalid_citation_output(monkeypatch):
    customer_id = uuid4()
    note_id = uuid4()
    context = ToolContext(
        access=SimpleNamespace(tenant_id=uuid4()),
        user=SimpleNamespace(id=uuid4(), tenant_id=uuid4()),
        agent_run_id=uuid4(),
    )
    monkeypatch.setattr(
        memory_tool,
        "get_accessible_customer",
        lambda *_args: None,
    )
    monkeypatch.setattr(
        memory_tool,
        "recall_memory",
        lambda *_args: SimpleNamespace(
            to_dict=lambda: {
                "query": "What was agreed?",
                "customer_id": str(customer_id),
                "no_relevant_memory_found": False,
                "memories": [
                    {
                        "id": str(note_id),
                        "customer_id": str(customer_id),
                        "text": "Synthetic note.",
                        "note_type": "collector",
                        "author_id": str(uuid4()),
                        "source": "ui",
                        "created_at": "2026-12-01T10:00:00+00:00",
                        "relevance": 0.9,
                        "is_recent": True,
                        "citation": {
                            "type": "document_chunk",
                            "note_id": str(note_id),
                        },
                    }
                ],
            }
        ),
    )
    registry = ToolRegistry()
    register_memory_tool(registry, object(), allowed_customer_id=customer_id)

    outcome = asyncio.run(
        registry.dispatch(
            "recall_memory",
            {"query": "What was agreed?", "customer_id": str(customer_id)},
            context,
            tool_call_id="call-citation",
        )
    )

    assert outcome.success is False
    assert outcome.schema_valid_input is True
    assert outcome.schema_valid_output is False
