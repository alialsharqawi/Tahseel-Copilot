from __future__ import annotations

import math
from collections.abc import Sequence
from functools import lru_cache
from typing import Protocol

from sentence_transformers import SentenceTransformer

from core.config import get_embedding_model_name, get_embedding_model_revision

EMBEDDING_DIMENSION = 384
EMBEDDING_BATCH_SIZE = 32
EMBEDDING_MAX_TOKENS = 512


class EmbeddingError(RuntimeError):
    """Raised when an embedding model returns unusable vectors."""


class _Encoder(Protocol):
    tokenizer: object

    def encode(
        self,
        sentences: list[str],
        *,
        batch_size: int,
        convert_to_numpy: bool,
        normalize_embeddings: bool,
        show_progress_bar: bool,
    ) -> object: ...


@lru_cache(maxsize=1)
def _load_model() -> SentenceTransformer:
    try:
        revision = get_embedding_model_revision()
        model_options = {"device": "cpu"}
        if revision is not None:
            model_options["revision"] = revision
        model = SentenceTransformer(get_embedding_model_name(), **model_options)
    except (OSError, RuntimeError, ValueError) as exc:
        raise EmbeddingError("Unable to load the configured embedding model.") from exc
    get_dimension = getattr(model, "get_embedding_dimension", None)
    dimension = (
        get_dimension()
        if get_dimension is not None
        else model.get_sentence_embedding_dimension()
    )
    if dimension != EMBEDDING_DIMENSION:
        raise EmbeddingError(
            f"The configured embedding model must return {EMBEDDING_DIMENSION} dimensions."
        )
    model.max_seq_length = EMBEDDING_MAX_TOKENS
    return model


class MultilingualEmbeddingService:
    """Creates normalized Arabic and English vectors using multilingual E5."""

    def __init__(self, encoder: _Encoder | None = None) -> None:
        self._encoder = encoder

    def embed_passages(self, passages: Sequence[str]) -> list[list[float]]:
        return self._embed_unique(passages, prefix="passage: ")

    def embed_query(self, query: str) -> list[float]:
        if not query.strip():
            raise ValueError("A search query must not be empty.")
        return self._embed_unique([query], prefix="query: ")[0]

    def passage_token_count(self, passage: str) -> int:
        tokenizer = self._model().tokenizer
        try:
            encoded = tokenizer.encode(
                f"passage: {passage}",
                add_special_tokens=True,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            raise EmbeddingError("Unable to tokenize a policy passage.") from exc
        return len(encoded)

    def _embed_unique(
        self,
        texts: Sequence[str],
        *,
        prefix: str,
    ) -> list[list[float]]:
        if not texts:
            return []
        if any(not text.strip() for text in texts):
            raise ValueError("Passages to embed must not be empty.")

        unique_texts = list(dict.fromkeys(texts))
        try:
            vectors = self._model().encode(
                [f"{prefix}{text}" for text in unique_texts],
                batch_size=EMBEDDING_BATCH_SIZE,
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        except EmbeddingError:
            raise
        except (OSError, RuntimeError, ValueError) as exc:
            raise EmbeddingError("The embedding model failed to encode input.") from exc
        if hasattr(vectors, "tolist"):
            vectors = vectors.tolist()
        if not isinstance(vectors, list) or len(vectors) != len(unique_texts):
            raise EmbeddingError("The embedding model returned an invalid batch.")

        embeddings = [self._validate_vector(vector) for vector in vectors]
        by_text = dict(zip(unique_texts, embeddings, strict=True))
        return [by_text[text].copy() for text in texts]

    def _validate_vector(self, values: object) -> list[float]:
        if not isinstance(values, (list, tuple)) or len(values) != EMBEDDING_DIMENSION:
            raise EmbeddingError(
                f"Each embedding must contain exactly {EMBEDDING_DIMENSION} values."
            )
        try:
            vector = [float(value) for value in values]
        except (TypeError, ValueError) as exc:
            raise EmbeddingError(
                "The embedding model returned non-numeric values."
            ) from exc
        if not all(math.isfinite(value) for value in vector):
            raise EmbeddingError("The embedding model returned non-finite values.")
        return vector

    def _model(self) -> _Encoder:
        return self._encoder or _load_model()


@lru_cache(maxsize=1)
def get_embedding_service() -> MultilingualEmbeddingService:
    """Return the shared lazy-loaded CPU embedding service."""
    return MultilingualEmbeddingService()
