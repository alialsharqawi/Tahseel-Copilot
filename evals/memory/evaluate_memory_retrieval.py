from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import NAMESPACE_URL, uuid5

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIRECTORY = REPOSITORY_ROOT / "backend"
if str(BACKEND_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIRECTORY))

from services.embeddings import MultilingualEmbeddingService  # noqa: E402
from services.memory_retrieval import (  # noqa: E402
    DEFAULT_MIN_RELEVANCE,
    _cosine_similarity,
    recall_memory,
)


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


def evaluate_memory_retrieval(
    embedder: MultilingualEmbeddingService | None = None,
) -> dict[str, Any]:
    cases_path = Path(__file__).with_name("recall_quality_cases.json")
    dataset = json.loads(cases_path.read_text(encoding="utf-8"))
    top_k = dataset["top_k"]
    if not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer.")

    embedder = embedder or MultilingualEmbeddingService()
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
    case_results: list[dict[str, Any]] = []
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
        hit = (
            bool(relevant_ids.intersection(returned_ids))
            and not result.no_relevant_memory_found
        )
        hits += int(hit)
        case_results.append(
            {
                "id": case["id"],
                "language": case["language"],
                "status": "passed" if hit else "failed",
                "top_k_hit": bool(relevant_ids.intersection(returned_ids)),
                "no_relevant_memory_found": result.no_relevant_memory_found,
            }
        )

    total = len(retrieval_cases)
    recall_at_k = hits / total if total else None
    return {
        "status": "passed" if hits == total else "failed",
        "metrics": {
            "recall_at_k": recall_at_k,
        },
        "summary": {
            "total": total,
            "passed": hits,
            "failed": total - hits,
            "skipped": 0,
            "blocked": 0,
            "top_k": top_k,
            "minimum_relevance": DEFAULT_MIN_RELEVANCE,
        },
        "cases": case_results,
        "limitations": [
            "Small 3-case curated synthetic bilingual baseline with recent_count=0; measures semantic retrieval rather than recent-note inclusion or production quality.",
        ],
    }


def main() -> None:
    report = evaluate_memory_retrieval()
    top_k = report["summary"]["top_k"]
    for case in report["cases"]:
        print(
            f"{case['id']} ({case['language']}): "
            f"top{top_k}_hit={case['top_k_hit']}; no_relevant={case['no_relevant_memory_found']}"
        )
    print(f"Recall@{top_k}: {report['summary']['passed']}/{report['summary']['total']}")


if __name__ == "__main__":
    main()
