from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TypedDict

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY_ROOT / "backend"))

from services.embeddings import (  # noqa: E402
    EMBEDDING_MAX_TOKENS,
    MultilingualEmbeddingService,
)
from services.policy_documents import (  # noqa: E402
    chunk_policy_passages,
    parse_policy_document,
)

CHUNK_OVERLAP_TOKENS = 48


class RetrievalCase(TypedDict):
    id: str
    language: str
    query: str
    relevant_document_ids: list[str]


def main() -> None:
    cases_path = Path(__file__).with_name("policy_retrieval_cases.json")
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    top_k = cases.get("top_k")
    retrieval_cases = cases.get("cases")
    if not isinstance(top_k, int) or top_k < 1:
        raise ValueError("top_k must be a positive integer.")
    if not isinstance(retrieval_cases, list):
        raise ValueError("The retrieval cases file must contain a cases list.")

    embedder = MultilingualEmbeddingService()
    chunks: list[tuple[str, str]] = []
    for path in sorted((REPOSITORY_ROOT / "data" / "policies").glob("SD-*.md")):
        passages = parse_policy_document(path.name, path.read_bytes())
        document_chunks = chunk_policy_passages(
            passages,
            embedder.passage_token_count,
            max_tokens=EMBEDDING_MAX_TOKENS,
            overlap_tokens=CHUNK_OVERLAP_TOKENS,
        )
        chunks.extend((path.stem[:6], chunk.text) for chunk in document_chunks)

    passage_vectors = embedder.embed_passages([text for _, text in chunks])
    hits = 0
    for case in retrieval_cases:
        retrieval_case = _validate_case(case)
        query_vector = embedder.embed_query(retrieval_case["query"])
        scored_chunks = sorted(
            (
                (_dot_product(query_vector, vector), document_id)
                for (document_id, _), vector in zip(
                    chunks, passage_vectors, strict=True
                )
            ),
            reverse=True,
        )
        ranked_documents = _rank_unique_documents(scored_chunks, top_k)
        relevant = set(retrieval_case["relevant_document_ids"])
        hit = bool(relevant.intersection(ranked_documents))
        hits += int(hit)
        print(
            f"{retrieval_case['id']} ({retrieval_case['language']}): "
            f"top{top_k}={ranked_documents} hit={hit}"
        )

    print(f"Recall@{top_k}: {hits}/{len(retrieval_cases)}")


def _validate_case(value: object) -> RetrievalCase:
    if not isinstance(value, dict):
        raise ValueError("Each retrieval case must be an object.")
    case_id = value.get("id")
    language = value.get("language")
    query = value.get("query")
    relevant_document_ids = value.get("relevant_document_ids")
    if not isinstance(case_id, str) or not isinstance(language, str):
        raise ValueError("A retrieval case must have string id and language fields.")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("A retrieval case must have a non-empty query.")
    if not isinstance(relevant_document_ids, list) or not all(
        isinstance(document_id, str) for document_id in relevant_document_ids
    ):
        raise ValueError("relevant_document_ids must be a list of strings.")
    if not relevant_document_ids:
        raise ValueError("A retrieval case is missing required fields.")
    return {
        "id": case_id,
        "language": language,
        "query": query,
        "relevant_document_ids": relevant_document_ids,
    }


def _rank_unique_documents(
    scored_chunks: list[tuple[float, str]],
    top_k: int,
) -> list[str]:
    ranked: list[str] = []
    for _, document_id in scored_chunks:
        if document_id not in ranked:
            ranked.append(document_id)
            if len(ranked) == top_k:
                return ranked
    return ranked


def _dot_product(left: list[float], right: list[float]) -> float:
    return sum(
        left_value * right_value
        for left_value, right_value in zip(left, right, strict=True)
    )


if __name__ == "__main__":
    main()
