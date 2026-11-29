from __future__ import annotations

from db.models import DocumentChunk
from db.tenant_access import TenantScopedDataAccess
from services.embeddings import MultilingualEmbeddingService


def search_policy_chunks(
    query: str,
    access: TenantScopedDataAccess,
    embeddings: MultilingualEmbeddingService,
    *,
    limit: int = 5,
) -> list[DocumentChunk]:
    """Search policy chunks through the trusted tenant-scoped vector layer."""
    query_embedding = embeddings.embed_query(query)
    return access.search_vectors(DocumentChunk, query_embedding, limit=limit)
