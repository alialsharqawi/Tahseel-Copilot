from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from functools import lru_cache
from typing import Protocol

from sentence_transformers import SentenceTransformer

from core.config import get_embedding_model_name, get_embedding_model_revision

EMBEDDING_DIMENSION = 384
EMBEDDING_BATCH_SIZE = 32
EMBEDDING_MAX_TOKENS = 512
LONG_PASSAGE_CHUNK_TOKENS = 480
LONG_PASSAGE_OVERLAP_TOKENS = 48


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
        return self._token_count(f"passage: {passage}")

    def _token_count(self, prefixed_text: str) -> int:
        tokenizer = getattr(self._model(), "tokenizer", None)
        if tokenizer is None:
            return len(prefixed_text.split())
        hf_logger = logging.getLogger("transformers.tokenization_utils_base")
        previous_level = hf_logger.level
        try:
            hf_logger.setLevel(logging.ERROR)
            encoded = tokenizer.encode(
                prefixed_text,
                add_special_tokens=True,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            raise EmbeddingError("Unable to tokenize a policy passage.") from exc
        finally:
            hf_logger.setLevel(previous_level)
        return len(encoded)

    def _split_long_passage(self, text: str) -> list[str]:
        """Split a passage exceeding EMBEDDING_MAX_TOKENS into overlapping windows."""
        from services.policy_documents import (
            PolicyDocumentError,
            PolicyPassage,
            chunk_policy_passages,
        )

        try:
            chunks = chunk_policy_passages(
                [PolicyPassage(text)],
                self.passage_token_count,
                max_tokens=LONG_PASSAGE_CHUNK_TOKENS,
                overlap_tokens=LONG_PASSAGE_OVERLAP_TOKENS,
            )
            if chunks:
                return [chunk.text for chunk in chunks]
        except PolicyDocumentError:
            pass

        # Fallback for unbroken long tokens (e.g. URLs/base64 without spaces):
        # slice cleanly by characters so trailing text remains searchable.
        segments: list[str] = []
        step = max(len(text) // max((self.passage_token_count(text) // 256) + 1, 2), 64)
        overlap_chars = min(step // 4, 128)
        start = 0
        while start < len(text):
            end = min(start + step, len(text))
            candidate = text[start:end].strip()
            while (
                candidate
                and self.passage_token_count(candidate) > LONG_PASSAGE_CHUNK_TOKENS
            ):
                end = start + max((end - start) // 2, 1)
                candidate = text[start:end].strip()
            if candidate:
                segments.append(candidate)
            if end >= len(text):
                break
            start = max(end - overlap_chars, start + 1)
        return segments or [text]

    def _encode_batch(self, prefixed_texts: list[str]) -> list[list[float]]:
        try:
            vectors = self._model().encode(
                prefixed_texts,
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
        if not isinstance(vectors, list) or len(vectors) != len(prefixed_texts):
            raise EmbeddingError("The embedding model returned an invalid batch.")
        return [self._validate_vector(vector) for vector in vectors]

    @staticmethod
    def _mean_pool_and_normalize(vectors: Sequence[list[float]]) -> list[float]:
        if len(vectors) == 1:
            return vectors[0].copy()
        dim = len(vectors[0])
        count = float(len(vectors))
        pooled = [sum(vec[i] for vec in vectors) / count for i in range(dim)]
        norm = math.sqrt(sum(value * value for value in pooled))
        if norm == 0 or not math.isfinite(norm):
            raise EmbeddingError("The embedding model returned a zero-norm vector.")
        return [value / norm for value in pooled]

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
        if (
            prefix == "passage: "
            and getattr(self._model(), "tokenizer", None) is not None
        ):
            chunk_groups: list[list[str]] = []
            flat_prefixed: list[str] = []
            for text in unique_texts:
                if self.passage_token_count(text) > EMBEDDING_MAX_TOKENS:
                    parts = self._split_long_passage(text)
                else:
                    parts = [text]
                chunk_groups.append(parts)
                flat_prefixed.extend(f"{prefix}{part}" for part in parts)

            flat_vectors = self._encode_batch(flat_prefixed)
            embeddings: list[list[float]] = []
            cursor = 0
            for parts in chunk_groups:
                part_vectors = flat_vectors[cursor : cursor + len(parts)]
                cursor += len(parts)
                embeddings.append(self._mean_pool_and_normalize(part_vectors))
        else:
            embeddings = self._encode_batch(
                [f"{prefix}{text}" for text in unique_texts]
            )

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
