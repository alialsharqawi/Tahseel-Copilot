from __future__ import annotations

import math
import os
from pathlib import Path

MIN_SECRET_KEY_BYTES = 32
DEFAULT_ACCESS_TOKEN_TTL_MINUTES = 60
DEFAULT_DOCUMENT_STORAGE_DIR = "~/.local/share/tahseel/documents"
DEFAULT_EMBEDDING_MODEL = "intfloat/multilingual-e5-small"


class AuthConfigurationError(RuntimeError):
    """Raised when required authentication or database configuration is invalid."""


def get_database_url() -> str:
    """Return the configured SQLAlchemy database URL or fail closed."""
    database_url = os.getenv("DATABASE_URL", "")
    if not database_url or not database_url.strip():
        raise AuthConfigurationError(
            "DATABASE_URL must be set for database operations."
        )
    return database_url.strip()


def get_app_database_url() -> str:
    """Return the least-privilege runtime URL, falling back to DATABASE_URL."""
    app_database_url = os.getenv("APP_DATABASE_URL", "")
    if app_database_url and app_database_url.strip():
        return app_database_url.strip()
    return get_database_url()


def get_auth_secret_key() -> str:
    """Return the signing key for bearer tokens without altering secret characters."""
    secret_key = os.getenv("APP_SECRET_KEY", "")
    if not secret_key or not secret_key.strip():
        raise AuthConfigurationError(
            "APP_SECRET_KEY must be set and cannot be empty or whitespace-only."
        )
    if len(secret_key.encode("utf-8")) < MIN_SECRET_KEY_BYTES:
        raise AuthConfigurationError(
            f"APP_SECRET_KEY must be at least {MIN_SECRET_KEY_BYTES} bytes."
        )
    return secret_key


def get_access_token_ttl_minutes() -> int:
    """Return the access-token lifetime in minutes."""
    raw = os.getenv("ACCESS_TOKEN_TTL_MINUTES", "").strip()
    if not raw:
        return DEFAULT_ACCESS_TOKEN_TTL_MINUTES
    try:
        ttl = int(raw)
    except ValueError as exc:
        raise AuthConfigurationError(
            "ACCESS_TOKEN_TTL_MINUTES must be an integer."
        ) from exc
    if ttl < 1:
        raise AuthConfigurationError("ACCESS_TOKEN_TTL_MINUTES must be at least 1.")
    return ttl


def get_document_storage_dir() -> Path:
    """Return the configured persistent directory for original policy documents."""
    configured = os.getenv("DOCUMENT_STORAGE_DIR", "").strip()
    if not configured:
        configured = DEFAULT_DOCUMENT_STORAGE_DIR
    return Path(configured).expanduser().resolve()


def get_embedding_model_name() -> str:
    """Return the configured multilingual embedding model name."""
    model_name = os.getenv("EMBEDDING_MODEL", DEFAULT_EMBEDDING_MODEL).strip()
    return model_name or DEFAULT_EMBEDDING_MODEL


def get_embedding_model_revision() -> str | None:
    """Return an optional immutable revision for the configured embedding model."""
    revision = os.getenv("EMBEDDING_MODEL_REVISION", "").strip()
    return revision or None


def _get_relevance_threshold(env_name: str, default: float) -> float:
    raw = os.getenv(env_name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise AuthConfigurationError(f"{env_name} must be a valid number.") from exc
    if not math.isfinite(value) or not -1.0 <= value <= 1.0:
        raise AuthConfigurationError(f"{env_name} must be between -1 and 1.")
    return value


def get_policy_min_relevance(default: float = 0.8365) -> float:
    """Return the configured cosine-similarity threshold for policy RAG retrieval."""
    return _get_relevance_threshold("POLICY_MIN_RELEVANCE", default)


def get_memory_min_relevance(default: float = 0.83) -> float:
    """Return the configured cosine-similarity threshold for customer memory recall."""
    return _get_relevance_threshold("MEMORY_MIN_RELEVANCE", default)
