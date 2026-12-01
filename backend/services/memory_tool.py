"""Read-only customer-memory tool exposed to the T-043 agent loop."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from auth.dependencies import get_accessible_customer
from services.embeddings import MultilingualEmbeddingService
from services.memory_retrieval import RECALL_MEMORY_TOOL_SPEC, recall_memory
from services.tool_registry import Tool, ToolContext, ToolRegistry

_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["query", "customer_id", "memories", "no_relevant_memory_found"],
    "properties": {
        "query": {"type": "string"},
        "customer_id": {"type": "string", "format": "uuid"},
        "no_relevant_memory_found": {"type": "boolean"},
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "required": [
                    "id",
                    "customer_id",
                    "text",
                    "note_type",
                    "author_id",
                    "source",
                    "created_at",
                    "relevance",
                    "is_recent",
                    "citation",
                ],
                "properties": {
                    "id": {"type": "string", "format": "uuid"},
                    "customer_id": {"type": "string", "format": "uuid"},
                    "text": {"type": "string"},
                    "note_type": {"type": "string"},
                    "author_id": {"type": "string", "format": "uuid"},
                    "source": {"type": "string"},
                    "created_at": {"type": "string", "format": "date-time"},
                    "relevance": {"type": "number"},
                    "is_recent": {"type": "boolean"},
                    "citation": {
                        "type": "object",
                        "required": ["type", "note_id"],
                        "properties": {
                            "type": {"const": "customer_note"},
                            "note_id": {"type": "string", "format": "uuid"},
                        },
                        "additionalProperties": False,
                    },
                },
                "additionalProperties": False,
            },
        },
    },
    "additionalProperties": False,
}


def register_memory_tool(
    registry: ToolRegistry,
    embeddings: MultilingualEmbeddingService,
    *,
    allowed_customer_id: UUID | None = None,
) -> None:
    """Register recall with tenant and customer access from trusted context."""

    async def handle(arguments: dict[str, Any], context: ToolContext) -> dict[str, Any]:
        customer_id = UUID(arguments["customer_id"])
        if allowed_customer_id is not None and customer_id != allowed_customer_id:
            raise ValueError("Memory recall is limited to the requested customer.")
        get_accessible_customer(context.access, context.user, customer_id)
        return recall_memory(
            arguments["query"], customer_id, context.access, embeddings
        ).to_dict()

    registry.register(
        Tool(
            name="recall_memory",
            description=RECALL_MEMORY_TOOL_SPEC["function"]["description"],
            input_schema=RECALL_MEMORY_TOOL_SPEC["function"]["parameters"],
            output_schema=_OUTPUT_SCHEMA,
            handler=handle,
        )
    )
