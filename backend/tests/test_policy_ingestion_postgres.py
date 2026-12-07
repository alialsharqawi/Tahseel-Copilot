from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import date
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from api.v1.documents import upload_policy_document
from api.v1.schemas import PolicyDocumentType
from auth.dependencies import AuthenticatedUser
from auth.permissions import Role
from db.models import Document, DocumentChunk, Tenant, User
from db.tenant_access import TenantContext, TenantScopedDataAccess
from services.embeddings import EMBEDDING_DIMENSION
from services.policy_retrieval import retrieve_policy, search_policy_chunks

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = BACKEND_DIR / "alembic.ini"


class FixedEmbeddings:
    def passage_token_count(self, text: str) -> int:
        return len(text.split())

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        return [self._vector() for _ in passages]

    def embed_query(self, query: str) -> list[float]:
        return self._vector()

    @staticmethod
    def _vector() -> list[float]:
        return [1.0] + [0.0] * (EMBEDDING_DIMENSION - 1)


@pytest.fixture
def postgres_session(monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    database_url = os.getenv("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip(
            "Set TEST_DATABASE_URL to run policy-ingestion PostgreSQL integration tests."
        )

    monkeypatch.setenv("DATABASE_URL", database_url)
    command.upgrade(Config(str(ALEMBIC_CONFIG)), "head")

    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            session = Session(
                bind=connection,
                join_transaction_mode="create_savepoint",
            )
            try:
                yield session
            finally:
                session.close()
                transaction.rollback()
    finally:
        engine.dispose()


def test_policy_upload_persists_vectors_and_scopes_search_by_tenant(
    postgres_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    tenant_a = Tenant(name="Synthetic Policy Tenant A", industry="distribution")
    tenant_b = Tenant(name="Synthetic Policy Tenant B", industry="distribution")
    postgres_session.add_all((tenant_a, tenant_b))
    postgres_session.flush()

    user_id = uuid4()
    user = User(
        tenant_id=tenant_a.id,
        name="Synthetic Finance Manager",
        email=f"{user_id}@example.test",
        password_hash="synthetic-test-hash",
        role=Role.FINANCE_MANAGER.value,
    )
    user_b_id = uuid4()
    user_b = User(
        tenant_id=tenant_b.id,
        name="Synthetic Other Tenant User",
        email=f"{user_b_id}@example.test",
        password_hash="synthetic-test-hash",
        role=Role.OWNER.value,
    )
    postgres_session.add_all((user, user_b))
    postgres_session.flush()

    uploader = AuthenticatedUser(
        id=user.id,
        tenant_id=tenant_a.id,
        name=user.name,
        email=user.email,
        role=Role.FINANCE_MANAGER,
    )
    access_a = TenantScopedDataAccess(
        postgres_session,
        TenantContext(tenant_a.id),
    )
    access_b = TenantScopedDataAccess(
        postgres_session,
        TenantContext(tenant_b.id),
    )
    embeddings = FixedEmbeddings()
    effective_date = date(2026, 1, 1)
    source = (
        "# §4.1 Payment Terms\n"
        "Customers receive a 30-day payment period.\n\n"
        "# §4.2 مهلة السداد\n"
        "تُمنح الشركة مهلة سداد مدتها ثلاثون يوماً.\n"
    ).encode("utf-8")
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))

    response = upload_policy_document(
        file=UploadFile(filename="credit-policy.md", file=BytesIO(source)),
        document_type=PolicyDocumentType.CREDIT_POLICY,
        effective_date=effective_date,
        uploader=uploader,
        access=access_a,
        db=postgres_session,
        embeddings=embeddings,
    )

    document = access_a.get(Document, response.id)
    assert document is not None
    assert document.name == "credit-policy.md"
    assert document.type == PolicyDocumentType.CREDIT_POLICY.value
    assert document.uploaded_by == user.id
    assert document.effective_date == effective_date
    assert access_b.list(Document) == []

    with pytest.raises(HTTPException) as duplicate_error:
        upload_policy_document(
            file=UploadFile(filename="credit-policy.md", file=BytesIO(source)),
            document_type=PolicyDocumentType.CREDIT_POLICY,
            effective_date=effective_date,
            uploader=uploader,
            access=access_a,
            db=postgres_session,
            embeddings=embeddings,
        )
    assert duplicate_error.value.status_code == 409
    assert len(access_a.list(Document)) == 1

    stored_file = tmp_path.joinpath(*document.storage_path.split("/"))
    assert stored_file.read_bytes() == source

    other_document = access_b.insert(
        Document,
        {
            "name": "Other tenant policy",
            "type": PolicyDocumentType.CREDIT_POLICY.value,
            "storage_path": "synthetic/other-tenant.md",
            "uploaded_by": user_b.id,
        },
    )
    other_chunk = access_b.insert(
        DocumentChunk,
        {
            "document_id": other_document.id,
            "policy_type": PolicyDocumentType.CREDIT_POLICY.value,
            "section": "§4.1",
            "effective_date": effective_date,
            "text": "Other tenant policy passage.",
            "embedding": embeddings.embed_passages(["Other tenant policy passage."])[0],
        },
    )

    chunks = access_a.list(DocumentChunk)
    assert len(chunks) == response.chunk_count == 2
    assert {chunk.section for chunk in chunks} == {"§4.1", "§4.2"}
    assert all(chunk.document_id == document.id for chunk in chunks)
    assert all(chunk.tenant_id == tenant_a.id for chunk in chunks)
    assert all(chunk.effective_date == effective_date for chunk in chunks)
    assert all(len(chunk.embedding) == EMBEDDING_DIMENSION for chunk in chunks)

    results_a = search_policy_chunks("payment policy", access_a, embeddings)
    results_b = search_policy_chunks("payment policy", access_b, embeddings)
    assert {chunk.id for chunk in results_a} == {chunk.id for chunk in chunks}
    assert {chunk.id for chunk in results_b} == {other_chunk.id}
    assert all(chunk.tenant_id == tenant_a.id for chunk in results_a)
    assert all(chunk.tenant_id == tenant_b.id for chunk in results_b)

    retrieved_a = retrieve_policy("payment policy", access_a, embeddings)
    retrieved_b = retrieve_policy("payment policy", access_b, embeddings)
    cited_documents_a = {passage.citation.document for passage in retrieved_a.passages}
    cited_documents_b = {passage.citation.document for passage in retrieved_b.passages}
    assert cited_documents_a == {document.name}
    assert cited_documents_b == {other_document.name}
