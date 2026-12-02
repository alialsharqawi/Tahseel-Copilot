from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from db.models import CustomerNote
from services.memory_retrieval import RECALL_MEMORY_TOOL_SPEC, recall_memory


AGREEMENT = [1.0] + [0.0] * 383
UNRELATED = [0.0, 1.0] + [0.0] * 382


class FakeEmbeddings:
    def embed_query(self, query: str) -> list[float]:
        assert query.strip()
        return AGREEMENT


def _note(customer_id, text: str, embedding: list[float], created_at: datetime):
    return SimpleNamespace(
        id=uuid4(),
        customer_id=customer_id,
        text=text,
        note_type="collector",
        author_id=uuid4(),
        source="ui",
        created_at=created_at,
        embedding=embedding,
        deleted_at=None,
    )


class FakeAccess:
    tenant_id = uuid4()

    def __init__(self, recent=(), semantic=()):
        self.recent = list(recent)
        self.semantic = list(semantic)
        self.list_conditions = None
        self.vector_conditions = None

    def list(self, model, *conditions, **kwargs):
        assert model is CustomerNote
        self.list_conditions = conditions
        return self.recent[: kwargs["limit"]]

    def search_vectors(self, model, embedding, *conditions, limit):
        assert model is CustomerNote
        assert embedding == AGREEMENT
        self.vector_conditions = conditions
        return self.semantic[:limit]


def test_arabic_question_recalls_arabic_agreement_and_cites_original_note():
    customer_id = uuid4()
    arabic_note = _note(
        customer_id,
        "اتفقنا أن يحول العميل الدفعة يوم الجمعة بعد مراجعة الفاتورة.",
        AGREEMENT,
        datetime(2026, 11, 20, tzinfo=timezone.utc),
    )
    access = FakeAccess(semantic=[arabic_note])

    result = recall_memory(
        "ماذا اتفقنا بخصوص موعد الدفع؟", customer_id, access, FakeEmbeddings()
    )
    payload = result.to_dict()

    assert result.no_relevant_memory_found is False
    assert payload["memories"][0]["text"] == arabic_note.text
    assert payload["memories"][0]["citation"]["note_id"] == str(arabic_note.id)
    assert len(access.vector_conditions) == 1
    assert access.vector_conditions[0].right.value == customer_id


def test_mixed_language_query_keeps_recent_english_note_and_relevant_older_note():
    customer_id = uuid4()
    now = datetime(2026, 11, 30, tzinfo=timezone.utc)
    older = _note(
        customer_id,
        "اتفقنا على تحويل الدفعة يوم الجمعة — payment on Friday.",
        AGREEMENT,
        datetime(2026, 10, 1, tzinfo=timezone.utc),
    )
    recent = _note(
        customer_id,
        "Customer asked us to call after the invoice review.",
        UNRELATED,
        now,
    )
    access = FakeAccess(recent=[recent], semantic=[older, recent])

    result = recall_memory(
        "When did we agree to payment? موعد الدفع",
        customer_id,
        access,
        FakeEmbeddings(),
    )

    memories = {memory.id: memory for memory in result.memories}
    assert memories[older.id].relevance == 1.0
    assert memories[recent.id].is_recent is True
    assert len(memories) == 2


def test_missing_relevant_memory_is_explicit_even_when_recent_context_is_returned():
    customer_id = uuid4()
    recent = _note(
        customer_id,
        "Customer prefers email contact.",
        UNRELATED,
        datetime(2026, 11, 30, tzinfo=timezone.utc),
    )

    result = recall_memory(
        "What payment date was agreed?",
        customer_id,
        FakeAccess(recent=[recent]),
        FakeEmbeddings(),
    )

    assert result.no_relevant_memory_found is True
    assert result.memories[0].is_recent is True
    assert RECALL_MEMORY_TOOL_SPEC["function"]["name"] == "recall_memory"
