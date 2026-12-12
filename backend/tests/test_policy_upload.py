from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from auth.dependencies import AuthenticatedUser, get_current_user, get_tenant_access
from auth.permissions import Role
from db.models import AuditLog, Document, DocumentChunk
from db.session import get_db
from main import app
from services.embeddings import (
    EMBEDDING_DIMENSION,
    EmbeddingError,
    get_embedding_service,
)
from core.request_size_limit import POLICY_UPLOAD_MAX_REQUEST_BYTES

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
POLICY_FILE = (
    REPOSITORY_ROOT / "data" / "policies" / "SD-004-five-day-grace-period-ar.md"
)


class FakeDatabase:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.fail_on_commit_integrity = False
        self.on_rollback = None

    def commit(self) -> None:
        if self.fail_on_commit_integrity:
            orig = SimpleNamespace(
                diag=SimpleNamespace(
                    constraint_name="uq_documents_tenant_name_type_effective_date"
                )
            )
            raise IntegrityError("INSERT INTO documents", {}, orig)
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1
        if self.on_rollback is not None:
            self.on_rollback()


class FakeTenantAccess:
    def __init__(self, tenant_id) -> None:
        self.tenant_id = tenant_id
        self.documents: list[SimpleNamespace] = []
        self.chunks: list[SimpleNamespace] = []
        self.audit_logs: list[SimpleNamespace] = []
        self.fail_on_chunk_insert = False

    def get(self, model: type, record_id: object) -> SimpleNamespace | None:
        if model is Document:
            for doc in self.documents:
                if getattr(doc, "id", None) == record_id:
                    return doc
        return None

    def list(self, model: type, *conditions) -> list[SimpleNamespace]:
        if model is Document:
            return list(self.documents)
        if model is DocumentChunk:
            return list(self.chunks)
        return []

    def insert(self, model: type, values: dict[str, object]) -> SimpleNamespace:
        if model is DocumentChunk and self.fail_on_chunk_insert:
            raise SQLAlchemyError("synthetic database failure")
        record = SimpleNamespace(**values, tenant_id=self.tenant_id)
        if getattr(record, "id", None) is None:
            record.id = uuid4()
        if model is Document:
            self.documents.append(record)
        elif model is DocumentChunk:
            self.chunks.append(record)
        elif model is AuditLog:
            self.audit_logs.append(record)
        return record

    def clear_pending_records(self) -> None:
        self.documents.clear()
        self.chunks.clear()
        self.audit_logs.clear()


class FakeEmbeddings:
    def passage_token_count(self, text: str) -> int:
        return len(text.split())

    def embed_passages(self, passages: list[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (EMBEDDING_DIMENSION - 1) for _ in passages]


@pytest.fixture
def policy_upload(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser]]:
    tenant_id = uuid4()
    user = AuthenticatedUser(
        id=uuid4(),
        tenant_id=tenant_id,
        name="Synthetic Finance Manager",
        email="manager@example.test",
        role=Role.FINANCE_MANAGER,
    )
    access = FakeTenantAccess(tenant_id)
    db = FakeDatabase()
    db.on_rollback = access.clear_pending_records
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path))

    def database_dependency() -> Iterator[FakeDatabase]:
        yield db

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_tenant_access] = lambda: access
    app.dependency_overrides[get_db] = database_dependency
    app.dependency_overrides[get_embedding_service] = lambda: FakeEmbeddings()
    try:
        with TestClient(app) as client:
            yield client, access, db, user
    finally:
        app.dependency_overrides.clear()


def test_upload_stores_bilingual_chunks_and_tenant_metadata(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
    tmp_path: Path,
) -> None:
    client, access, db, user = policy_upload
    source = POLICY_FILE.read_bytes()

    response = client.post(
        "/api/v1/documents",
        files={"file": (POLICY_FILE.name, source, "text/markdown")},
        data={"document_type": "payment_terms", "effective_date": "2026-01-01"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["tenant_id"] == str(user.tenant_id)
    assert body["type"] == "payment_terms"
    assert body["chunk_count"] == len(access.chunks)
    assert any("§4.1" in section for section in body["sections"])
    assert len(access.audit_logs) == 1
    assert access.audit_logs[0].action == "document.upload"
    assert access.audit_logs[0].entity_type == "document"
    assert db.commits == 1
    assert db.rollbacks == 0
    assert len(access.documents) == 1
    assert access.documents[0].tenant_id == user.tenant_id
    assert all(chunk.tenant_id == user.tenant_id for chunk in access.chunks)
    assert any(chunk.section and "§4.1" in chunk.section for chunk in access.chunks)
    assert all(
        chunk.text.strip() not in {"English", "العربية"} for chunk in access.chunks
    )
    assert any("مهلة سماح" in chunk.text for chunk in access.chunks)
    assert all(len(chunk.embedding) == EMBEDDING_DIMENSION for chunk in access.chunks)
    stored_file = tmp_path.joinpath(*access.documents[0].storage_path.split("/"))
    assert stored_file.read_bytes() == source


def test_upload_rejects_unsupported_and_invalid_files(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
) -> None:
    client, access, db, _ = policy_upload

    unsupported = client.post(
        "/api/v1/documents",
        files={"file": ("policy.pdf", b"pdf bytes", "application/pdf")},
        data={"document_type": "credit_policy"},
    )
    invalid_text = client.post(
        "/api/v1/documents",
        files={"file": ("policy.md", b"\xff", "text/markdown")},
        data={"document_type": "credit_policy"},
    )

    assert unsupported.status_code == 415
    assert invalid_text.status_code == 422
    assert access.documents == []
    assert access.chunks == []
    assert db.commits == 0


def test_duplicate_upload_is_rejected_within_tenant_but_allowed_across_tenants(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
) -> None:
    client, tenant_a_access, tenant_a_db, user = policy_upload
    upload = {
        "files": {
            "file": ("policy.md", b"## Policy\nText.", "text/markdown"),
        },
        "data": {"document_type": "credit_policy"},
    }

    first = client.post("/api/v1/documents", **upload)
    duplicate = client.post("/api/v1/documents", **upload)

    assert first.status_code == 201
    assert duplicate.status_code == 409
    assert duplicate.json() == {
        "detail": "The same document already exists in this tenant."
    }
    assert tenant_a_db.commits == 1

    tenant_b_id = uuid4()
    tenant_b_access = FakeTenantAccess(tenant_b_id)
    tenant_b_db = FakeDatabase()
    tenant_b_user = AuthenticatedUser(
        id=uuid4(),
        tenant_id=tenant_b_id,
        name="Synthetic Tenant B Manager",
        email="manager-b@example.test",
        role=Role.FINANCE_MANAGER,
    )

    def tenant_b_database_dependency() -> Iterator[FakeDatabase]:
        yield tenant_b_db

    app.dependency_overrides[get_current_user] = lambda: tenant_b_user
    app.dependency_overrides[get_tenant_access] = lambda: tenant_b_access
    app.dependency_overrides[get_db] = tenant_b_database_dependency
    tenant_b_upload = client.post("/api/v1/documents", **upload)

    assert tenant_b_upload.status_code == 201
    assert tenant_b_access.documents[0].tenant_id != user.tenant_id
    assert tenant_b_db.commits == 1
    assert tenant_a_access.documents[0].tenant_id == user.tenant_id


def test_upload_rejects_oversized_files(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
) -> None:
    client, access, db, _ = policy_upload

    response = client.post(
        "/api/v1/documents",
        files={
            "file": (
                "policy.txt",
                b"x" * (5 * 1024 * 1024 + 1),
                "text/plain",
            )
        },
        data={"document_type": "credit_policy"},
    )

    assert response.status_code == 413
    assert access.documents == []
    assert db.commits == 0


def test_upload_rejects_oversized_multipart_body_before_file_parsing(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
) -> None:
    client, access, db, _ = policy_upload

    response = client.post(
        "/api/v1/documents",
        files={
            "file": (
                "policy.txt",
                b"x" * POLICY_UPLOAD_MAX_REQUEST_BYTES,
                "text/plain",
            )
        },
        data={"document_type": "credit_policy"},
    )

    assert response.status_code == 413
    assert response.json() == {"detail": "Upload request body exceeds the 6 MiB limit."}
    assert access.documents == []
    assert access.chunks == []
    assert db.commits == 0


def test_upload_returns_unprocessable_for_an_unchunkable_token(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
) -> None:
    client, access, db, _ = policy_upload

    class OversizedTokenEmbeddings(FakeEmbeddings):
        def passage_token_count(self, text: str) -> int:
            return 513 if "oversized" in text else super().passage_token_count(text)

    app.dependency_overrides[get_embedding_service] = lambda: OversizedTokenEmbeddings()
    response = client.post(
        "/api/v1/documents",
        files={"file": ("policy.md", b"## Policy\noversized", "text/markdown")},
        data={"document_type": "credit_policy"},
    )

    assert response.status_code == 422
    assert "single token" in response.json()["detail"]
    assert access.documents == []
    assert db.commits == 0


def test_embedding_failure_returns_service_unavailable(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
    tmp_path: Path,
) -> None:
    client, access, db, _ = policy_upload

    class FailingEmbeddings(FakeEmbeddings):
        def embed_passages(self, passages: list[str]) -> list[list[float]]:
            raise EmbeddingError("synthetic embedding failure")

    app.dependency_overrides[get_embedding_service] = lambda: FailingEmbeddings()
    response = client.post(
        "/api/v1/documents",
        files={"file": ("policy.md", b"## Policy\nText.", "text/markdown")},
        data={"document_type": "credit_policy"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Policy embeddings are unavailable."
    assert access.documents == []
    assert db.commits == 0
    assert list(tmp_path.iterdir()) == []


def test_upload_enforces_manager_permission(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
) -> None:
    client, access, db, manager = policy_upload
    collector = AuthenticatedUser(
        id=uuid4(),
        tenant_id=manager.tenant_id,
        name="Synthetic Collector",
        email="collector@example.test",
        role=Role.COLLECTOR,
    )
    app.dependency_overrides[get_current_user] = lambda: collector

    response = client.post(
        "/api/v1/documents",
        files={"file": ("policy.md", b"## Policy\nText.", "text/markdown")},
        data={"document_type": "credit_policy"},
    )

    assert response.status_code == 403
    assert access.documents == []
    assert db.commits == 0


def test_database_failure_rolls_back_and_removes_uploaded_source(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
    tmp_path: Path,
) -> None:
    client, access, db, _ = policy_upload
    access.fail_on_chunk_insert = True

    response = client.post(
        "/api/v1/documents",
        files={"file": ("policy.md", b"## Policy\nText.", "text/markdown")},
        data={"document_type": "credit_policy"},
    )

    assert response.status_code == 500
    assert response.json()["detail"] == "The document could not be stored."
    assert db.rollbacks == 1
    assert list(tmp_path.rglob("*.*")) == []


def test_duplicate_unique_constraint_rolls_back_and_removes_uploaded_source(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
    tmp_path: Path,
) -> None:
    client, access, db, _ = policy_upload
    db.fail_on_commit_integrity = True

    response = client.post(
        "/api/v1/documents",
        files={"file": ("policy.md", b"## Policy\nText.", "text/markdown")},
        data={"document_type": "credit_policy"},
    )

    assert response.status_code == 409
    assert response.json() == {
        "detail": "The same document already exists in this tenant."
    }
    assert db.commits == 0
    assert db.rollbacks == 1
    assert access.documents == []
    assert access.chunks == []
    assert list(tmp_path.rglob("*.*")) == []


def test_get_policy_document_chunks_returns_passages_and_enforces_rbac_and_404(
    policy_upload: tuple[TestClient, FakeTenantAccess, FakeDatabase, AuthenticatedUser],
) -> None:
    client, access, _db, manager = policy_upload
    source = POLICY_FILE.read_bytes()
    uploaded = client.post(
        "/api/v1/documents",
        files={"file": (POLICY_FILE.name, source, "text/markdown")},
        data={"document_type": "payment_terms"},
    )
    assert uploaded.status_code == 201
    doc_id = uploaded.json()["id"]

    res = client.get(f"/api/v1/documents/{doc_id}/chunks")
    assert res.status_code == 200
    payload = res.json()
    assert payload["document_id"] == doc_id
    assert payload["document_name"] == POLICY_FILE.name
    assert len(payload["chunks"]) == len(access.chunks)
    assert all(chunk["text"] for chunk in payload["chunks"])

    missing = client.get(f"/api/v1/documents/{uuid4()}/chunks")
    assert missing.status_code == 404

    collector = AuthenticatedUser(
        id=uuid4(),
        tenant_id=manager.tenant_id,
        name="Synthetic Collector",
        email="collector@example.test",
        role=Role.COLLECTOR,
    )
    app.dependency_overrides[get_current_user] = lambda: collector
    forbidden = client.get(f"/api/v1/documents/{doc_id}/chunks")
    assert forbidden.status_code == 403
