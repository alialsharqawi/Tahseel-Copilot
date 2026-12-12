from __future__ import annotations

import logging
from datetime import date
from pathlib import PurePosixPath
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from api.v1.schemas import (
    PolicyDocumentChunkResponse,
    PolicyDocumentChunksResponse,
    PolicyDocumentResponse,
    PolicyDocumentType,
)
from auth.dependencies import (
    AuthenticatedUser,
    get_tenant_access,
    require_permission,
)
from auth.permissions import Permission
from core.config import get_document_storage_dir
from db.models import AuditLog, Document, DocumentChunk
from db.session import get_db
from db.tenant_access import TenantScopedDataAccess
from services.document_storage import DocumentStorage
from services.embeddings import (
    EMBEDDING_MAX_TOKENS,
    EmbeddingError,
    MultilingualEmbeddingService,
    get_embedding_service,
)
from services.policy_documents import (
    PolicyDocumentError,
    SUPPORTED_POLICY_SUFFIXES,
    chunk_policy_passages,
    parse_policy_document,
)

router = APIRouter(prefix="/documents", tags=["documents"])
logger = logging.getLogger(__name__)
MAX_POLICY_DOCUMENT_BYTES = 5 * 1024 * 1024
CHUNK_OVERLAP_TOKENS = 48


@router.get(
    "",
    response_model=list[PolicyDocumentResponse],
    summary="List uploaded tenant policy documents",
    responses={
        401: {"description": "Authentication is required."},
        403: {
            "description": "Only Owners and Finance Managers can view policy documents."
        },
    },
)
def list_policy_documents(
    _caller: AuthenticatedUser = Depends(
        require_permission(Permission.IMPORT_DATA_AND_POLICIES)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
) -> list[PolicyDocumentResponse]:
    """Return all uploaded documents for the caller's tenant with chunk counts."""
    documents = access.list(Document, order_by=Document.created_at.desc())
    if not documents:
        return []
    document_ids = [doc.id for doc in documents]
    chunk_counts: dict[object, int] = {}
    sections_by_doc: dict[object, list[str]] = {}
    if isinstance(db, Session):
        rows = db.execute(
            select(DocumentChunk.document_id, func.count(DocumentChunk.id))
            .where(
                DocumentChunk.tenant_id == access.tenant_id,
                DocumentChunk.document_id.in_(document_ids),
            )
            .group_by(DocumentChunk.document_id)
        ).all()
        chunk_counts = {doc_id: int(count) for doc_id, count in rows}

        section_rows = db.execute(
            select(DocumentChunk.document_id, DocumentChunk.section)
            .where(
                DocumentChunk.tenant_id == access.tenant_id,
                DocumentChunk.document_id.in_(document_ids),
                DocumentChunk.section.is_not(None),
            )
            .order_by(DocumentChunk.section, DocumentChunk.id)
        ).all()
        for doc_id, section in section_rows:
            if section:
                bucket = sections_by_doc.setdefault(doc_id, [])
                if section not in bucket:
                    bucket.append(section)
    else:
        for chunk in access.list(
            DocumentChunk, DocumentChunk.document_id.in_(document_ids)
        ):
            chunk_counts[chunk.document_id] = chunk_counts.get(chunk.document_id, 0) + 1
            section = getattr(chunk, "section", None)
            if section:
                bucket = sections_by_doc.setdefault(chunk.document_id, [])
                if section not in bucket:
                    bucket.append(section)

    return [
        PolicyDocumentResponse(
            id=doc.id,
            tenant_id=doc.tenant_id,
            name=doc.name,
            type=PolicyDocumentType(doc.type),
            effective_date=doc.effective_date,
            chunk_count=chunk_counts.get(doc.id, 0),
            sections=sections_by_doc.get(doc.id, []),
            created_at=getattr(doc, "created_at", None),
        )
        for doc in documents
    ]


@router.get(
    "/{document_id}/chunks",
    response_model=PolicyDocumentChunksResponse,
    summary="List indexed passages and sections for a policy document",
    responses={
        401: {"description": "Authentication is required."},
        403: {
            "description": "Only Owners and Finance Managers can view policy document passages."
        },
        404: {"description": "Policy document not found."},
    },
)
def get_policy_document_chunks(
    document_id: UUID,
    _caller: AuthenticatedUser = Depends(
        require_permission(Permission.IMPORT_DATA_AND_POLICIES)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
) -> PolicyDocumentChunksResponse:
    """Return all indexed chunks and section labels for one tenant-scoped document."""
    document = access.get(Document, document_id)
    if document is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Policy document not found.",
        )

    chunks = access.list(
        DocumentChunk,
        DocumentChunk.document_id == document.id,
    )
    ordered_chunks = sorted(
        chunks,
        key=lambda chunk: (chunk.section or "", str(getattr(chunk, "id", ""))),
    )

    return PolicyDocumentChunksResponse(
        document_id=document.id,
        document_name=document.name,
        document_type=PolicyDocumentType(document.type),
        effective_date=document.effective_date,
        chunks=[
            PolicyDocumentChunkResponse(
                id=chunk.id,
                section=chunk.section,
                page=chunk.page,
                text=chunk.text,
            )
            for chunk in ordered_chunks
        ],
    )


@router.post(
    "",
    response_model=PolicyDocumentResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload and index a policy document",
    responses={
        401: {"description": "Authentication is required."},
        403: {"description": "Only Owners and Finance Managers can upload documents."},
        409: {"description": "The same document already exists in this tenant."},
        413: {"description": "The uploaded file exceeds the size limit."},
        415: {"description": "Only Markdown and UTF-8 text files are supported."},
        422: {"description": "The document is empty or cannot be parsed."},
        500: {"description": "The document could not be stored."},
        503: {"description": "The policy embedding model is unavailable."},
    },
)
def upload_policy_document(
    file: UploadFile = File(...),
    document_type: PolicyDocumentType = Form(...),
    effective_date: date | None = Form(None),
    uploader: AuthenticatedUser = Depends(
        require_permission(Permission.IMPORT_DATA_AND_POLICIES)
    ),
    access: TenantScopedDataAccess = Depends(get_tenant_access),
    db: Session = Depends(get_db),
    embeddings: MultilingualEmbeddingService = Depends(get_embedding_service),
) -> PolicyDocumentResponse:
    """Parse, chunk, embed, and store a policy document for the caller's tenant."""
    display_name = _display_filename(file.filename)
    if not display_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A filename is required.",
        )

    try:
        content = file.file.read(MAX_POLICY_DOCUMENT_BYTES + 1)
    finally:
        file.file.close()
    if len(content) > MAX_POLICY_DOCUMENT_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="The uploaded document exceeds the 5 MiB limit.",
        )

    try:
        passages = parse_policy_document(display_name, content)
    except PolicyDocumentError as exc:
        unsupported = (
            PurePosixPath(display_name).suffix.lower() not in SUPPORTED_POLICY_SUFFIXES
        )
        raise HTTPException(
            status_code=(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE
                if unsupported
                else status.HTTP_422_UNPROCESSABLE_CONTENT
            ),
            detail=str(exc),
        ) from exc

    duplicate_conditions = (
        Document.name == display_name,
        Document.type == document_type.value,
        Document.effective_date.is_(effective_date)
        if effective_date is None
        else Document.effective_date == effective_date,
    )
    existing_documents = access.list(Document, *duplicate_conditions)
    if existing_documents:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The same document already exists in this tenant.",
        )

    try:
        chunks = chunk_policy_passages(
            passages,
            embeddings.passage_token_count,
            max_tokens=EMBEDDING_MAX_TOKENS,
            overlap_tokens=CHUNK_OVERLAP_TOKENS,
        )
        vectors = embeddings.embed_passages([chunk.text for chunk in chunks])
    except PolicyDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except EmbeddingError as exc:
        logger.exception(
            "Unable to generate policy embeddings",
            extra={"tenant_id": str(uploader.tenant_id)},
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Policy embeddings are unavailable.",
        ) from exc
    document_id = uuid4()
    storage = DocumentStorage(get_document_storage_dir())
    try:
        storage_path = storage.save(
            uploader.tenant_id,
            document_id,
            display_name,
            content,
        )
    except OSError as exc:
        logger.exception(
            "Unable to persist policy source file",
            extra={"tenant_id": str(uploader.tenant_id)},
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The document could not be stored.",
        ) from exc

    committed = False
    try:
        document = access.insert(
            Document,
            {
                "id": document_id,
                "name": display_name,
                "type": document_type.value,
                "storage_path": storage_path,
                "uploaded_by": uploader.id,
                "effective_date": effective_date,
            },
        )
        for chunk, embedding in zip(chunks, vectors, strict=True):
            access.insert(
                DocumentChunk,
                {
                    "document_id": document.id,
                    "policy_type": document_type.value,
                    "section": chunk.section,
                    "page": chunk.page,
                    "effective_date": effective_date,
                    "text": chunk.text,
                    "embedding": embedding,
                },
            )
        access.insert(
            AuditLog,
            {
                "user_id": uploader.id,
                "action": "document.upload",
                "entity_type": "document",
                "entity_id": str(document.id),
                "before": None,
                "after": {
                    "name": document.name,
                    "type": document.type,
                    "effective_date": (
                        effective_date.isoformat() if effective_date else None
                    ),
                    "chunk_count": len(chunks),
                },
            },
        )
        db.commit()
        committed = True
    except SQLAlchemyError as exc:
        db.rollback()
        if isinstance(exc, IntegrityError):
            diag = getattr(exc.orig, "diag", None)
            constraint_name = getattr(diag, "constraint_name", "") or ""
            if "uq_documents_tenant_name_type" in str(constraint_name):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The same document already exists in this tenant.",
                ) from exc
        logger.exception(
            "Unable to commit policy document ingestion",
            extra={"tenant_id": str(uploader.tenant_id)},
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The document could not be stored.",
        ) from exc
    finally:
        if not committed:
            try:
                storage.delete(storage_path)
            except OSError:
                logger.exception(
                    "Unable to remove an uncommitted policy source file",
                    extra={"tenant_id": str(uploader.tenant_id)},
                )

    unique_sections: list[str] = []
    for chunk in chunks:
        if chunk.section and chunk.section not in unique_sections:
            unique_sections.append(chunk.section)

    return PolicyDocumentResponse(
        id=document.id,
        tenant_id=document.tenant_id,
        name=document.name,
        type=PolicyDocumentType(document.type),
        effective_date=document.effective_date,
        chunk_count=len(chunks),
        sections=unique_sections,
        created_at=getattr(document, "created_at", None),
    )


def _display_filename(filename: str | None) -> str:
    if filename is None:
        return ""
    return PurePosixPath(filename.replace("\\", "/")).name
