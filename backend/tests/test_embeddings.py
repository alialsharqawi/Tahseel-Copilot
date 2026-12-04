from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from services import embeddings as embeddings_module
from db.tenant_access import TenantContext, TenantScopedDataAccess
from services.embeddings import (
    EMBEDDING_DIMENSION,
    EmbeddingError,
    MultilingualEmbeddingService,
)
from services.policy_retrieval import search_policy_chunks


class FakeEncoder:
    def __init__(self, vector_size: int = EMBEDDING_DIMENSION) -> None:
        self.calls: list[tuple[list[str], dict[str, object]]] = []
        self.vector_size = vector_size
        self.tokenizer = SimpleNamespace(encode=lambda text, **_: text.split())

    def encode(self, sentences: list[str], **kwargs: object) -> list[list[float]]:
        self.calls.append((sentences, kwargs))
        return [[1.0] + [0.0] * (self.vector_size - 1) for _ in sentences]


def test_embeddings_use_e5_prefixes_batch_and_reuse_duplicate_passages() -> None:
    encoder = FakeEncoder()
    service = MultilingualEmbeddingService(encoder)

    vectors = service.embed_passages(["نص عربي", "policy text", "نص عربي"])
    query = service.embed_query("سؤال مختلط")

    assert len(vectors) == 3
    assert vectors[0] == vectors[2]
    assert len(vectors[0]) == EMBEDDING_DIMENSION
    assert query == vectors[0]
    assert len(encoder.calls) == 2
    assert encoder.calls[0][0] == ["passage: نص عربي", "passage: policy text"]
    assert encoder.calls[1][0] == ["query: سؤال مختلط"]
    assert encoder.calls[0][1]["batch_size"] == 32
    assert encoder.calls[0][1]["normalize_embeddings"] is True


@pytest.mark.parametrize(
    "values",
    [
        [0.0],
        [float("nan")] * EMBEDDING_DIMENSION,
    ],
)
def test_embedding_rejects_wrong_dimensions_and_non_finite_values(
    values: list[float],
) -> None:
    class InvalidEncoder(FakeEncoder):
        def encode(self, sentences: list[str], **kwargs: object) -> list[list[float]]:
            return [values for _ in sentences]

    with pytest.raises(EmbeddingError):
        MultilingualEmbeddingService(InvalidEncoder()).embed_query("query")


@pytest.mark.parametrize("failure_type", [OSError, RuntimeError, ValueError])
def test_embedding_wraps_model_execution_failures(
    failure_type: type[Exception],
) -> None:
    class FailingEncoder(FakeEncoder):
        def encode(self, sentences: list[str], **kwargs: object) -> list[list[float]]:
            raise failure_type("synthetic model failure")

    with pytest.raises(EmbeddingError, match="failed to encode"):
        MultilingualEmbeddingService(FailingEncoder()).embed_query("query")


def test_model_loading_failures_are_reported_as_embedding_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embeddings_module._load_model.cache_clear()
    monkeypatch.setattr(
        embeddings_module,
        "SentenceTransformer",
        Mock(side_effect=OSError("synthetic model download failure")),
    )

    with pytest.raises(EmbeddingError, match="Unable to load"):
        embeddings_module._load_model()

    embeddings_module._load_model.cache_clear()


def test_model_loading_uses_configured_revision(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embeddings_module._load_model.cache_clear()
    monkeypatch.setenv("EMBEDDING_MODEL_REVISION", "synthetic-commit")
    monkeypatch.setenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-small")
    model = SimpleNamespace(
        get_embedding_dimension=lambda: EMBEDDING_DIMENSION,
        max_seq_length=None,
    )
    constructor = Mock(return_value=model)
    monkeypatch.setattr(embeddings_module, "SentenceTransformer", constructor)

    try:
        assert embeddings_module._load_model() is model
    finally:
        embeddings_module._load_model.cache_clear()

    constructor.assert_called_once_with(
        "intfloat/multilingual-e5-small",
        device="cpu",
        revision="synthetic-commit",
    )


def test_empty_embedding_inputs_are_rejected_or_returned_without_model_calls() -> None:
    encoder = FakeEncoder()
    service = MultilingualEmbeddingService(encoder)

    assert service.embed_passages([]) == []
    with pytest.raises(ValueError, match="must not be empty"):
        service.embed_passages(["  "])
    with pytest.raises(ValueError, match="must not be empty"):
        service.embed_query(" ")
    assert not encoder.calls


def test_passage_token_count_includes_e5_prefix() -> None:
    service = MultilingualEmbeddingService(FakeEncoder())

    assert service.passage_token_count("one two") == 3


def test_policy_search_delegates_to_tenant_scoped_vector_query() -> None:
    query_vector = [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)
    embeddings = SimpleNamespace(embed_query=lambda query: query_vector)
    session = Mock()
    session.scalars.return_value.all.return_value = []
    access = TenantScopedDataAccess(session, TenantContext(uuid4()))

    results = search_policy_chunks("policy query", access, embeddings)

    assert results == []
    statement = session.scalars.call_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect())).lower()
    where_position = sql.index("where")
    tenant_position = sql.index("document_chunks.tenant_id", where_position)
    order_position = sql.index("order by")
    limit_position = sql.index("limit")
    assert where_position < tenant_position < order_position < limit_position
