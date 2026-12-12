from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
import os
from pathlib import Path
import time
from types import SimpleNamespace
from uuid import UUID, uuid4

from fastapi import HTTPException, UploadFile
import pytest

from api.v1.imports import confirm_import, create_import_preview
from auth.dependencies import AuthenticatedUser
from auth.permissions import Role
from configuration.schemas import TenantSettingsSchema
from core.config import (
    AuthConfigurationError,
    get_memory_min_relevance,
    get_policy_min_relevance,
)
from db.models import (
    AgentRun,
    AuditLog,
    Customer,
    CustomerNote,
    Document,
    DocumentChunk,
    DraftVersion,
    Invoice,
    Payment,
    PolicyRule,
    PromiseToPay,
    Recommendation,
    TenantSettings,
    User,
)
from services.data_import import (
    ImportPreviewAlreadyConfirmedError,
    PREVIEW_TTL_SECONDS,
    _cleanup_expired_previews,
    _preview_staging_dir,
    consume_preview,
    decode_preview,
    encode_preview,
    normalize_customer_name_key,
    preview_records,
    suggest_mapping,
)
from services.memory_retrieval import recall_memory
from services.policy_retrieval import retrieve_policy
from services.recommendations import RecommendationService


class _MemoryAccess:
    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id
        self.records: dict[type[object], list[object]] = {}

    def get(self, model: type[object], record_id: UUID) -> object | None:
        key_attr = "tenant_id" if model is TenantSettings else "id"
        for record in self.records.get(model, []):
            if (
                getattr(record, "tenant_id", self.tenant_id) == self.tenant_id
                and getattr(record, key_attr, None) == record_id
                and getattr(record, "deleted_at", None) is None
            ):
                return record
        return None

    def list(
        self,
        model: type[object],
        *conditions: object,
        limit: int | None = None,
        for_update: bool = False,
        **_kwargs: object,
    ) -> list[object]:
        del for_update
        rows = [
            record
            for record in self.records.get(model, [])
            if getattr(record, "tenant_id", self.tenant_id) == self.tenant_id
            and getattr(record, "deleted_at", None) is None
        ]
        for condition in conditions:
            left = getattr(condition, "left", None)
            right = getattr(condition, "right", None)
            if left is None or right is None:
                continue
            field_name = getattr(left, "name", None)
            expected = getattr(right, "value", None)
            if field_name is None:
                continue
            op_name = getattr(getattr(condition, "operator", None), "__name__", "")
            if op_name == "in_op" and isinstance(expected, (list, tuple, set)):
                rows = [r for r in rows if getattr(r, field_name, None) in expected]
            elif op_name == "eq":
                rows = [r for r in rows if getattr(r, field_name, None) == expected]
        return rows[:limit] if limit is not None else rows

    def insert(self, model: type[object], values: dict[str, object]) -> object:
        record = SimpleNamespace(
            id=uuid4(),
            tenant_id=self.tenant_id,
            deleted_at=None,
            created_at=values.get("created_at") or datetime.now(timezone.utc),
            **{k: v for k, v in values.items() if k != "created_at"},
        )
        self.records.setdefault(model, []).append(record)
        return record

    def search_vectors(
        self,
        model: type[object],
        _embedding: list[float],
        *_extra: object,
        limit: int,
    ) -> list[object]:
        return list(self.records.get(model, []))[:limit]


class _FakeSession:
    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id
        self.commits = 0
        self.rollbacks = 0
        self.flushes = 0

    def scalar(self, _stmt):
        return SimpleNamespace(id=self.tenant_id)

    @contextmanager
    def begin_nested(self):
        yield

    def flush(self) -> None:
        self.flushes += 1

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


# ---------------------------------------------------------------------------
# 1. Recommendation generation deduplication (timeout / double-click safety)
# ---------------------------------------------------------------------------


def test_generate_recommendation_deduplicates_recent_pending_call() -> None:
    tenant_id = uuid4()
    user_id = uuid4()
    customer_id = uuid4()
    access = _MemoryAccess(tenant_id)
    session = _FakeSession(tenant_id)
    user = AuthenticatedUser(user_id, tenant_id, "Owner", "o@example.test", Role.OWNER)

    customer = SimpleNamespace(
        id=customer_id,
        tenant_id=tenant_id,
        name="Alpha Co",
        tier="regular",
        preferred_channel="call",
        assigned_collector=None,
    )
    invoice = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number="INV-REC-1",
        invoice_date=date(2026, 10, 1),
        due_date=date(2026, 10, 31),
        amount=Decimal("5000.00"),
        paid_amount=Decimal("0.00"),
        status="open",
    )
    access.records[User] = [
        SimpleNamespace(
            id=user_id,
            tenant_id=tenant_id,
            name="Owner",
            email="o@example.test",
            role="OWNER",
        )
    ]
    access.records[Customer] = [customer]
    access.records[Invoice] = [invoice]
    access.records[Payment] = []
    access.records[PromiseToPay] = []
    access.records[CustomerNote] = []
    access.records[Recommendation] = []
    access.records[DraftVersion] = []
    access.records[PolicyRule] = []
    access.records[DocumentChunk] = []
    access.records[TenantSettings] = [
        SimpleNamespace(
            tenant_id=tenant_id,
            settings=TenantSettingsSchema().model_dump(mode="json"),
        )
    ]

    class _StubEmbeddings:
        def embed_query(self, _query: str) -> list[float]:
            return [1.0, 0.0]

    service = RecommendationService(access, session)  # type: ignore[arg-type]
    first = asyncio.run(
        service.generate_recommendation(
            current_user=user,
            customer_id=customer_id,
            embeddings=_StubEmbeddings(),  # type: ignore[arg-type]
            report_date=date(2026, 11, 20),
            include_draft=False,
        )
    )
    second = asyncio.run(
        service.generate_recommendation(
            current_user=user,
            customer_id=customer_id,
            embeddings=_StubEmbeddings(),  # type: ignore[arg-type]
            report_date=date(2026, 11, 20),
            include_draft=False,
        )
    )
    assert second.id == first.id
    assert len(access.records[Recommendation]) == 1
    assert len(access.records[AgentRun]) == 1

    # Once decided, generating again creates a fresh recommendation.
    first.status = "approved"
    third = asyncio.run(
        service.generate_recommendation(
            current_user=user,
            customer_id=customer_id,
            embeddings=_StubEmbeddings(),  # type: ignore[arg-type]
            report_date=date(2026, 11, 20),
            include_draft=False,
        )
    )
    assert third.id != first.id
    assert len(access.records[Recommendation]) == 2


# ---------------------------------------------------------------------------
# 2. Import preview PII purge, replay prevention, and temp-file cleanup
# ---------------------------------------------------------------------------


def test_import_confirm_purges_staged_pii_and_blocks_all_skipped_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "test-preview-purge-secret-at-least-32-bytes")
    tenant_id = uuid4()
    user_id = uuid4()
    user = AuthenticatedUser(user_id, tenant_id, "Owner", "o@example.test", Role.OWNER)
    access = _MemoryAccess(tenant_id)
    session = _FakeSession(tenant_id)

    csv_body = (
        "customer_name,invoice_number,invoice_date,due_date,invoice_amount,phone\n"
        "Secret PII Customer,INV-PII-1,2026-10-01,2026-10-31,invalid-amt,+201009998888\n"
    )
    upload = UploadFile(filename="pii.csv", file=BytesIO(csv_body.encode("utf-8")))
    preview = asyncio.run(
        create_import_preview(
            upload,
            date(2026, 11, 1),
            user,
            "",
            None,
            "",
            access,  # type: ignore[arg-type]
        )
    )
    token = preview["preview_token"]

    # First attempt without skipping invalid row returns 422 AND does NOT consume preview.
    with pytest.raises(HTTPException) as err_422:
        confirm_import(token, "[]", "[]", user, access, session)  # type: ignore[arg-type]
    assert err_422.value.status_code == 422

    # Retry skipping row 2 succeeds (even with 0 imported rows) and consumes the preview.
    confirmed = confirm_import(token, "[2]", "[]", user, access, session)  # type: ignore[arg-type]
    assert confirmed["invoices_created"] == 0
    assert confirmed["rows_skipped"] == 1
    assert len(access.list(AuditLog)) == 1

    # Verify PII is purged from the staged preview file on disk.
    import jwt

    claims = jwt.decode(
        token, "test-preview-purge-secret-at-least-32-bytes", algorithms=["HS256"]
    )
    staged_file = _preview_staging_dir() / f"{claims['preview_id']}.json"
    raw = staged_file.read_text(encoding="utf-8")
    assert "Secret PII Customer" not in raw
    assert "+201009998888" not in raw
    assert '"consumed": true' in raw

    # Replaying the exact same token returns HTTP 409 and does NOT duplicate AuditLog.
    with pytest.raises(HTTPException) as err_409:
        confirm_import(token, "[2]", "[]", user, access, session)  # type: ignore[arg-type]
    assert err_409.value.status_code == 409
    assert len(access.list(AuditLog)) == 1


def test_cleanup_expired_previews_removes_old_json_and_tmp_files(
    tmp_path: Path,
) -> None:
    old_json = tmp_path / "0123456789abcdef0123456789abcdef.json"
    old_tmp = tmp_path / ".0123456789abcdef0123456789abcdef.xyz.tmp"
    fresh_json = tmp_path / "fedcba9876543210fedcba9876543210.json"
    old_json.write_text("{}", encoding="utf-8")
    old_tmp.write_text("partial", encoding="utf-8")
    fresh_json.write_text("{}", encoding="utf-8")

    now_ts = time.time()
    stale_mtime = now_ts - (PREVIEW_TTL_SECONDS + 120)
    os.utime(old_json, (stale_mtime, stale_mtime))
    os.utime(old_tmp, (stale_mtime, stale_mtime))

    _cleanup_expired_previews(tmp_path, now_ts)
    assert not old_json.exists()
    assert not old_tmp.exists()
    assert fresh_json.exists()


def test_consume_preview_raises_already_confirmed_on_decode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "test-consume-token-secret-at-least-32-bytes")
    token = encode_preview({"tenant_id": "t1", "user_id": "u1", "rows": [{"a": "1"}]})
    assert decode_preview(token)["rows"] == [{"a": "1"}]
    consume_preview(token)
    with pytest.raises(ImportPreviewAlreadyConfirmedError):
        decode_preview(token)


# ---------------------------------------------------------------------------
# 3. Arabic customer name normalization during import preview & upsert
# ---------------------------------------------------------------------------


def test_arabic_customer_name_normalization_prevents_duplicate_customers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(
        "APP_SECRET_KEY", "test-arabic-norm-secret-key-at-least-32-bytes"
    )
    assert normalize_customer_name_key(
        "شركة الأمل للتجارة"
    ) == normalize_customer_name_key("  شركه  الامل للتجاره ")
    assert normalize_customer_name_key("مؤسسة النورى") == normalize_customer_name_key(
        "مؤسسه النوري"
    )
    assert normalize_customer_name_key(
        "شَرِكَةُ الأملـ للتجارة"
    ) == normalize_customer_name_key("شركة الامل للتجارة")

    headers = [
        "Customer",
        "Invoice Number",
        "Invoice Date",
        "Due Date",
        "Amount",
        "Sales Rep",
    ]
    mapping = suggest_mapping(headers)
    rows = [
        dict(
            zip(
                headers,
                [
                    "شركة الأمل للتجارة",
                    "INV-AR-1",
                    "2026-10-01",
                    "2026-10-31",
                    "1000",
                    "Ahmed",
                ],
            )
        ),
        dict(
            zip(
                headers,
                [
                    "شركه  الامل للتجاره",
                    "INV-AR-2",
                    "2026-10-05",
                    "2026-11-05",
                    "2000",
                    "Mona",
                ],
            )
        ),
    ]
    preview = preview_records(headers, rows, mapping, date(2026, 11, 10))
    assert preview["summary"]["customers"] == 1
    assert preview["summary"]["invoices"] == 2
    assert any(w["field"] == "sales_rep" for w in preview["warnings"])

    # Confirm against an existing DB customer with Arabic spelling variant -> reuses it (0 new customers)
    tenant_id = uuid4()
    user_id = uuid4()
    user = AuthenticatedUser(user_id, tenant_id, "Owner", "o@example.test", Role.OWNER)
    access = _MemoryAccess(tenant_id)
    session = _FakeSession(tenant_id)
    existing_customer = SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        name="شركة الأمل للتجارة",
        sales_rep=None,
        payment_terms="Net 30",
    )
    access.records[Customer] = [existing_customer]
    access.records[Invoice] = []
    access.records[Payment] = []

    csv_body = (
        "customer_name,invoice_number,invoice_date,due_date,invoice_amount\n"
        "شركه  الامل للتجاره,INV-AR-10,2026-10-01,2026-10-31,1500.00\n"
        "شَرِكَةُ الأملـ للتجارة,INV-AR-11,2026-10-05,2026-11-05,2500.00\n"
    )
    upload = UploadFile(filename="ar.csv", file=BytesIO(csv_body.encode("utf-8")))
    staged = asyncio.run(
        create_import_preview(
            upload,
            date(2026, 11, 10),
            user,
            "",
            None,
            "",
            access,  # type: ignore[arg-type]
        )
    )
    confirmed = confirm_import(
        staged["preview_token"],
        "[]",
        "[]",
        user,
        access,
        session,  # type: ignore[arg-type]
    )
    assert confirmed["customers_created"] == 0
    assert confirmed["invoices_created"] == 2
    assert len(access.records[Customer]) == 1
    assert all(
        inv.customer_id == existing_customer.id for inv in access.records[Invoice]
    )


# ---------------------------------------------------------------------------
# 4. Env-configurable RAG thresholds (POLICY_MIN_RELEVANCE / MEMORY_MIN_RELEVANCE)
# ---------------------------------------------------------------------------


def test_rag_relevance_thresholds_respect_env_overrides_and_validate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("POLICY_MIN_RELEVANCE", raising=False)
    monkeypatch.delenv("MEMORY_MIN_RELEVANCE", raising=False)
    assert get_policy_min_relevance() == pytest.approx(0.8365)
    assert get_memory_min_relevance() == pytest.approx(0.83)

    monkeypatch.setenv("POLICY_MIN_RELEVANCE", "0.78")
    monkeypatch.setenv("MEMORY_MIN_RELEVANCE", "0.75")
    assert get_policy_min_relevance() == pytest.approx(0.78)
    assert get_memory_min_relevance() == pytest.approx(0.75)

    # Verify retrieve_policy & recall_memory honor env overrides when min_relevance is omitted.
    tenant_id = uuid4()
    customer_id = uuid4()
    doc_id = uuid4()
    access = _MemoryAccess(tenant_id)
    access.records[Document] = [
        SimpleNamespace(id=doc_id, tenant_id=tenant_id, name="SD-004")
    ]
    access.records[DocumentChunk] = [
        SimpleNamespace(
            id=uuid4(),
            tenant_id=tenant_id,
            document_id=doc_id,
            customer_id=None,
            section="§4.1",
            page=None,
            effective_date=None,
            text="Five-day grace period.",
            # Cosine similarity with [1.0, 0.0] is 0.80 -> fails 0.8365, passes 0.78!
            embedding=[0.8, 0.6],
        )
    ]
    access.records[CustomerNote] = [
        SimpleNamespace(
            id=uuid4(),
            tenant_id=tenant_id,
            customer_id=customer_id,
            note_type="collector",
            text="Customer promised to pay next Tuesday.",
            author_id=uuid4(),
            source="ui",
            created_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
            deleted_at=None,
            embedding=[0.8, 0.6],
        )
    ]

    class _UnitEmbeddings:
        def embed_query(self, _q: str) -> list[float]:
            return [1.0, 0.0]

    pol_res = retrieve_policy(
        "grace period",
        access,
        _UnitEmbeddings(),  # type: ignore[arg-type]
    )
    assert pol_res.no_relevant_policy_found is False
    assert len(pol_res.passages) == 1

    mem_res = recall_memory(
        "promise",
        customer_id,
        access,
        _UnitEmbeddings(),  # type: ignore[arg-type]
    )
    assert mem_res.no_relevant_memory_found is False
    assert len(mem_res.memories) == 1

    # Invalid env values fail closed with AuthConfigurationError.
    monkeypatch.setenv("POLICY_MIN_RELEVANCE", "1.5")
    with pytest.raises(AuthConfigurationError):
        get_policy_min_relevance()
    monkeypatch.setenv("MEMORY_MIN_RELEVANCE", "not-a-float")
    with pytest.raises(AuthConfigurationError):
        get_memory_min_relevance()
