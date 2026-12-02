from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from services.embeddings import MultilingualEmbeddingService  # noqa: E402
from services.memory_retrieval import _cosine_similarity, recall_memory  # noqa: E402


class EvaluationAccess:
    def __init__(self, notes: list[SimpleNamespace]) -> None:
        self.notes = notes
        self.tenant_id = uuid5(NAMESPACE_URL, "synthetic-memory-evaluation/tenant")

    def list(self, _model, *_conditions, **_options) -> list[SimpleNamespace]:
        return []

    def search_vectors(
        self, _model, query_vector: list[float], *_conditions, limit: int
    ) -> list[SimpleNamespace]:
        return sorted(
            self.notes,
            key=lambda note: _cosine_similarity(query_vector, note.embedding),
            reverse=True,
        )[:limit]


def main() -> None:
    cases_path = Path(__file__).with_name("recall_quality_cases.json")
    dataset = json.loads(cases_path.read_text(encoding="utf-8"))
    top_k = dataset["top_k"]
    if not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer.")

    embedder = MultilingualEmbeddingService()
    note_data = dataset["notes"]
    vectors = embedder.embed_passages([item["text"] for item in note_data])
    customer_id = uuid5(NAMESPACE_URL, "synthetic-memory-evaluation/customer")
    created_at = datetime(2026, 11, 30, tzinfo=timezone.utc)
    notes = [
        SimpleNamespace(
            id=uuid5(NAMESPACE_URL, f"synthetic-memory-evaluation/{item['id']}"),
            customer_id=customer_id,
            text=item["text"],
            note_type="collector",
            author_id=uuid5(NAMESPACE_URL, "synthetic-memory-evaluation/author"),
            source="ui",
            created_at=created_at,
            embedding=vector,
            deleted_at=None,
        )
        for item, vector in zip(note_data, vectors, strict=True)
    ]
    note_ids = {
        item["id"]: note.id for item, note in zip(note_data, notes, strict=True)
    }
    access = EvaluationAccess(notes)
    hits = 0
    retrieval_cases = dataset["cases"]
    for case in retrieval_cases:
        result = recall_memory(
            case["query"],
            customer_id,
            access,  # type: ignore[arg-type]
            embedder,
            recent_count=0,
            limit=top_k,
        )
        returned_ids = [memory.id for memory in result.memories]
        relevant_ids = {note_ids[note_id] for note_id in case["relevant_note_ids"]}
        hit = bool(relevant_ids.intersection(returned_ids))
        hits += int(hit)
        print(
            f"{case['id']} ({case['language']}): "
            f"top{top_k}_hit={hit}; no_relevant={result.no_relevant_memory_found}"
        )
    print(f"Recall@{top_k}: {hits}/{len(retrieval_cases)}")


if __name__ == "__main__":
    main()
