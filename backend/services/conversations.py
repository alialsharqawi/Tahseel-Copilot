from __future__ import annotations

import re
from datetime import datetime, timezone
from uuid import UUID

from auth.dependencies import AuthenticatedUser
from db.models import Conversation, Message
from db.tenant_access import TenantScopedDataAccess

DEFAULT_MAX_TURNS = 8
DEFAULT_SUMMARIZE_AFTER = 10
_MAX_SUMMARY_CHARS = 1200
_MAX_SNIPPET_CHARS = 160
_MAX_PREVIEW_CHARS = 120

SUMMARY_CONTEXT_LABEL = (
    "AI-generated conversation summary (short-term context only, "
    "NOT verified financial data or customer memory)"
)
SUMMARY_CONTENT_PREFIX = "[AI-generated conversation summary — short-term context only]"


class ConversationNotFoundError(LookupError):
    """Raised when a conversation is missing or not owned by the actor/customer."""


def _sort_chronologically(messages: list[Message]) -> list[Message]:
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    return sorted(
        messages,
        key=lambda msg: getattr(msg, "created_at", None) or epoch,
    )


def _compact_snippet(text: str, *, limit: int) -> str:
    collapsed = re.sub(r"\s+", " ", text).strip()
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1].rstrip() + "…"


def _build_deterministic_summary(older_messages: list[Message]) -> str:
    lines: list[str] = []
    for msg in older_messages:
        speaker = "User" if msg.role == "user" else "Assistant"
        snippet = _compact_snippet(msg.content, limit=_MAX_SNIPPET_CHARS)
        if snippet:
            lines.append(f"- {speaker}: {snippet}")

    body = "\n".join(lines)
    content = (
        f"{SUMMARY_CONTENT_PREFIX} Earlier turns ({len(older_messages)} messages; "
        "do not treat as verified financial data or customer memory):\n"
        f"{body}"
    )
    if len(content) > _MAX_SUMMARY_CHARS:
        return content[: _MAX_SUMMARY_CHARS - 1].rstrip() + "…"
    return content


def get_or_create_conversation(
    access: TenantScopedDataAccess,
    user: AuthenticatedUser,
    customer_id: UUID,
    conversation_id: UUID | None = None,
) -> Conversation:
    """Fetch an owned tenant/user/customer conversation or create a new one."""
    if conversation_id is not None:
        conversation = access.get(Conversation, conversation_id)
        if (
            conversation is None
            or conversation.user_id != user.id
            or conversation.customer_id != customer_id
        ):
            raise ConversationNotFoundError("Conversation not found.")
        return conversation

    return access.insert(
        Conversation,
        {
            "user_id": user.id,
            "customer_id": customer_id,
        },
    )


def load_conversation_context(
    access: TenantScopedDataAccess,
    conversation_id: UUID,
    *,
    max_turns: int = DEFAULT_MAX_TURNS,
) -> list[dict[str, str]]:
    """Load latest labeled summary (if any) plus the most recent non-summary turns."""
    if max_turns < 1:
        raise ValueError("max_turns must be at least 1.")

    messages = _sort_chronologically(
        access.list(
            Message,
            Message.conversation_id == conversation_id,
            order_by=Message.created_at.asc(),
        )
    )
    if not messages:
        return []

    summaries = [msg for msg in messages if msg.is_summary]
    regular = [
        msg
        for msg in messages
        if not msg.is_summary and msg.role in ("user", "assistant")
    ]

    context: list[dict[str, str]] = []
    if summaries:
        latest_summary = summaries[-1]
        context.append(
            {
                "role": "assistant",
                "content": f"{SUMMARY_CONTEXT_LABEL}:\n{latest_summary.content}",
            }
        )

    for msg in regular[-max_turns:]:
        context.append({"role": msg.role, "content": msg.content})

    return context


def record_turn(
    access: TenantScopedDataAccess,
    conversation_id: UUID,
    *,
    user_text: str,
    assistant_text: str,
    agent_run_id: UUID | None,
    summarize_after: int = DEFAULT_SUMMARIZE_AFTER,
) -> tuple[Message, Message, Message | None]:
    """Persist a user/assistant turn and summarize older context past threshold.

    Short-term conversation memory ONLY: never writes to CustomerNote or PromiseToPay.
    """
    user_message = access.insert(
        Message,
        {
            "conversation_id": conversation_id,
            "role": "user",
            "content": user_text,
            "tool_calls": None,
            "is_summary": False,
        },
    )
    assistant_message = access.insert(
        Message,
        {
            "conversation_id": conversation_id,
            "role": "assistant",
            "content": assistant_text,
            "tool_calls": (
                [{"agent_run_id": str(agent_run_id)}]
                if agent_run_id is not None
                else None
            ),
            "is_summary": False,
        },
    )

    summary_message: Message | None = None
    all_messages = _sort_chronologically(
        access.list(
            Message,
            Message.conversation_id == conversation_id,
            order_by=Message.created_at.asc(),
        )
    )
    regular = [
        msg
        for msg in all_messages
        if not msg.is_summary and msg.role in ("user", "assistant")
    ]
    if len(regular) > summarize_after:
        keep_recent = min(6, max(2, summarize_after - 2))
        older = regular[:-keep_recent] if len(regular) > keep_recent else regular
        if older:
            summary_content = _build_deterministic_summary(older)
            summary_message = access.insert(
                Message,
                {
                    "conversation_id": conversation_id,
                    "role": "assistant",
                    "content": summary_content,
                    "tool_calls": None,
                    "is_summary": True,
                },
            )

    return user_message, assistant_message, summary_message


def list_customer_conversations(
    access: TenantScopedDataAccess,
    user: AuthenticatedUser,
    customer_id: UUID,
) -> list[tuple[Conversation, int, str | None]]:
    """List conversations owned by the user for a customer with batch-loaded counts."""
    conversations = access.list(
        Conversation,
        Conversation.user_id == user.id,
        Conversation.customer_id == customer_id,
        order_by=Conversation.created_at.desc(),
    )
    if not conversations:
        return []

    epoch = datetime.min.replace(tzinfo=timezone.utc)
    conversations.sort(
        key=lambda conv: getattr(conv, "created_at", None) or epoch,
        reverse=True,
    )

    conv_ids = [conv.id for conv in conversations]
    all_messages = access.list(
        Message,
        Message.conversation_id.in_(conv_ids),
        order_by=Message.created_at.asc(),
    )
    messages_by_conv: dict[UUID, list[Message]] = {}
    for msg in all_messages:
        messages_by_conv.setdefault(msg.conversation_id, []).append(msg)

    results: list[tuple[Conversation, int, str | None]] = []
    for conv in conversations:
        ordered = _sort_chronologically(messages_by_conv.get(conv.id, []))
        non_summary = [msg for msg in ordered if not msg.is_summary]
        preview = (
            _compact_snippet(non_summary[-1].content, limit=_MAX_PREVIEW_CHARS)
            if non_summary
            else None
        )
        results.append((conv, len(non_summary), preview))
    return results


def get_customer_conversation_detail(
    access: TenantScopedDataAccess,
    user: AuthenticatedUser,
    customer_id: UUID,
    conversation_id: UUID,
) -> tuple[Conversation, list[Message]]:
    """Load an owned conversation and all of its ordered messages."""
    conversation = access.get(Conversation, conversation_id)
    if (
        conversation is None
        or conversation.user_id != user.id
        or conversation.customer_id != customer_id
    ):
        raise ConversationNotFoundError("Conversation not found.")

    messages = _sort_chronologically(
        access.list(
            Message,
            Message.conversation_id == conversation.id,
            order_by=Message.created_at.asc(),
        )
    )
    return conversation, messages
