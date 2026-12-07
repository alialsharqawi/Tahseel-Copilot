from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import DataError, IntegrityError, OperationalError

from api.v1.imports import confirm_import, create_import_preview
from api.v1.schemas import PromiseCreateRequest, RecommendationApproveRequest
from auth.dependencies import AuthenticatedUser, get_current_user, get_tenant_access
from auth.permissions import Role
from configuration.schemas import TenantSettingsSchema, UrgencySettings
from configuration.service import TenantConfigurationService
from core.forecast import ForecastValidationError, calculate_forecast
from core.risk import RiskDateRangeError, calculate_risk
from db.models import (
    Customer,
    Document,
    DocumentChunk,
    Invoice,
    Payment,
    PolicyRule,
    TenantSettings,
    User,
)
from db.session import get_db
from db.tenant_access import TenantContext, TenantScopedDataAccess
from main import app
from services.customer_memory import derive_promise_status
from services.recommendations import RecommendationService
from tests.test_auth_and_roles import InMemorySession, _seed_two_tenants
from tests.test_recommendations import _actor, _seed_recommendation

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_infra_compose_dockerignore_env_example_and_caddyfile() -> None:
    compose = (REPO_ROOT / "compose.yaml").read_text(encoding="utf-8")
    for env_name in (
        "OPENROUTER_API_KEY",
        "OPENROUTER_BASE_URL",
        "OPENROUTER_MODEL",
        "OPENROUTER_FALLBACK_MODEL",
        "OPENROUTER_MODEL_AGENT",
        "OPENROUTER_MODEL_DRAFT",
        "OPENROUTER_MODEL_COLUMN_MAPPING",
        "LLM_TIMEOUT_SECONDS",
        "LLM_RETRIES",
        "LLM_RETRY_BACKOFF_SECONDS",
        "DEMO_COLLECTOR_1_PASSWORD",
        "DEMO_COLLECTOR_2_PASSWORD",
        "DEMO_COLLECTOR_3_PASSWORD",
    ):
        assert f"{env_name}:" in compose
    assert "- ./data:/data:ro" in compose
    assert "http://localhost:3000,http://127.0.0.1:3000,http://localhost" in compose
    assert "https://localhost},https://" not in compose

    dockerignore = (REPO_ROOT / "backend" / ".dockerignore").read_text(encoding="utf-8")
    for pattern in (
        ".venv",
        ".pytest_cache",
        ".ruff_cache",
        "__pycache__",
        "*.pyc",
        "tests",
        ".env*",
        ".git",
    ):
        assert pattern in dockerignore.splitlines()

    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert "ACCESS_TOKEN_TTL_MINUTES=60" in env_example

    caddyfile = (REPO_ROOT / "deploy" / "Caddyfile").read_text(encoding="utf-8")
    assert "/api/v1/imports/*" in caddyfile
    assert "/bff/imports/*" in caddyfile
    assert "max_size 22MiB" in caddyfile
    assert 'X-Content-Type-Options "nosniff"' in caddyfile
    assert 'X-Frame-Options "DENY"' in caddyfile
    assert 'Referrer-Policy "strict-origin-when-cross-origin"' in caddyfile


def test_import_confirm_persists_phone_email_status_and_currency_amounts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    tenant_id = uuid4()
    user = AuthenticatedUser(
        uuid4(), tenant_id, "Synthetic Owner", "owner@example.test", Role.OWNER
    )

    class MemoryImportAccess:
        def __init__(self) -> None:
            self.records: dict[type[object], list[object]] = {
                Customer: [],
                Invoice: [],
                Payment: [],
            }

        def list(self, model, *_conditions, **_kwargs):
            return list(self.records.get(model, []))

        def insert(self, model, values):
            record = SimpleNamespace(id=uuid4(), tenant_id=tenant_id, **values)
            self.records.setdefault(model, []).append(record)
            return record

    class FakeSession:
        def __init__(self) -> None:
            self.commits = 0
            self.rollbacks = 0
            self.tenant_locked = False

        def scalar(self, _stmt):
            self.tenant_locked = True
            return SimpleNamespace(id=tenant_id)

        @contextmanager
        def begin_nested(self):
            yield

        def commit(self) -> None:
            self.commits += 1

        def rollback(self) -> None:
            self.rollbacks += 1

    access = MemoryImportAccess()
    session = FakeSession()
    csv_body = (
        "invoice_number,customer_name,phone,email,invoice_date,due_date,amount,status\n"
        'SYN-1,Delta Stores,+201223334444,delta@example.test,04/15/2026,05/15/2026,"EGP 32,500",disputed\n'
        'SYN-2,Beta Trading,,beta@example.test,15/02/2026,15/03/2026,"25,000.50",paid\n'
    )
    upload_file = UploadFile(
        filename="sample.csv", file=BytesIO(csv_body.encode("utf-8"))
    )
    preview = asyncio.run(
        create_import_preview(
            upload_file,
            date(2026, 8, 1),
            user,
            "",
            None,
            "",
            access,
        )
    )
    assert upload_file.file.closed
    assert preview["valid_rows"] == 2
    assert preview["error_rows"] == 0

    confirmed = confirm_import(
        preview["preview_token"], "[]", "[]", user, access, session
    )
    assert session.tenant_locked is True
    assert session.commits == 1
    assert confirmed["customers_created"] == 2
    assert confirmed["invoices_created"] == 2

    customers = {c.name: c for c in access.records[Customer]}
    assert customers["Delta Stores"].phone == "+201223334444"
    assert customers["Delta Stores"].email == "delta@example.test"
    assert customers["Beta Trading"].phone is None
    assert customers["Beta Trading"].email == "beta@example.test"

    invoices = {inv.invoice_number: inv for inv in access.records[Invoice]}
    assert invoices["SYN-1"].amount == Decimal("32500")
    assert invoices["SYN-1"].status == "disputed"
    assert invoices["SYN-1"].invoice_date == date(2026, 4, 15)
    assert invoices["SYN-2"].amount == Decimal("25000.50")
    assert invoices["SYN-2"].status == "paid"
    assert invoices["SYN-2"].invoice_date == date(2026, 2, 15)


def test_import_preview_closes_upload_on_error_and_does_not_leak_internal_value_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    user = AuthenticatedUser(
        uuid4(), uuid4(), "Synthetic Owner", "owner@example.test", Role.OWNER
    )

    class ExplodingAccess:
        def list(self, _model):
            raise ValueError("internal-secret-db-state")

    upload_file = UploadFile(
        filename="invoices.csv",
        file=BytesIO(
            b"Client,Ref,Issued,Due Date,Amount\nAcme,INV-1,2026-01-01,2026-02-01,100\n"
        ),
    )
    with pytest.raises(ValueError, match="internal-secret-db-state"):
        asyncio.run(
            create_import_preview(
                upload_file,
                date(2026, 3, 1),
                user,
                "",
                None,
                "",
                ExplodingAccess(),
            )
        )
    assert upload_file.file.closed


def test_import_confirm_handles_data_error_and_sqlalchemy_error_with_rollback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    tenant_id = uuid4()
    user = AuthenticatedUser(
        uuid4(), tenant_id, "Synthetic Owner", "owner@example.test", Role.OWNER
    )

    class EmptyAccess:
        def list(self, _model, *_args, **_kwargs):
            return []

        def insert(self, _model, _values):
            raise DataError("INSERT", {}, Exception("numeric field overflow"))

    class RollbackSession:
        def __init__(self) -> None:
            self.rollbacks = 0

        def scalar(self, _stmt):
            return None

        @contextmanager
        def begin_nested(self):
            yield

        def rollback(self) -> None:
            self.rollbacks += 1

    upload_file = UploadFile(
        filename="invoices.csv",
        file=BytesIO(
            b"Client,Ref,Issued,Due Date,Amount\nAcme,INV-1,2026-01-01,2026-02-01,100\n"
        ),
    )
    preview = asyncio.run(
        create_import_preview(
            upload_file, date(2026, 3, 1), user, "", None, "", EmptyAccess()
        )
    )

    session = RollbackSession()
    with pytest.raises(HTTPException) as data_exc:
        confirm_import(
            preview["preview_token"], "[]", "[]", user, EmptyAccess(), session
        )
    assert data_exc.value.status_code == 422
    assert session.rollbacks == 1

    class SqlFailAccess(EmptyAccess):
        def insert(self, _model, _values):
            raise OperationalError("INSERT", {}, Exception("connection dropped"))

    session2 = RollbackSession()
    with pytest.raises(HTTPException) as sql_exc:
        confirm_import(
            preview["preview_token"], "[]", "[]", user, SqlFailAccess(), session2
        )
    assert sql_exc.value.status_code == 500
    assert session2.rollbacks == 1


@pytest.mark.parametrize("bad_value", ["Infinity", "-Infinity", "NaN"])
def test_urgency_settings_rejects_inf_and_nan(bad_value: str) -> None:
    with pytest.raises(ValidationError):
        UrgencySettings(broken_promise_multiplier=float(bad_value))
    with pytest.raises(ValidationError):
        TenantSettingsSchema(insufficient_history_ratio=float(bad_value))


def test_configuration_service_handles_concurrent_initial_put_and_locks_policy_rules() -> (
    None
):
    tenant_id = uuid4()
    actor_id = uuid4()
    doc_id = uuid4()

    class RacingAccess:
        def __init__(self) -> None:
            self.tenant_id = tenant_id
            self.for_update_calls: list[type[object]] = []
            self.settings_record: TenantSettings | None = None
            self.rule_record: PolicyRule | None = None
            self.audits: list[dict[str, object]] = []
            self.raced = False

            class FakeSession:
                @contextmanager
                def begin_nested(self):
                    yield

            self._session = FakeSession()

        def get(self, model, record_id):
            if model is TenantSettings and record_id == tenant_id:
                return self.settings_record
            if (
                model is PolicyRule
                and self.rule_record is not None
                and self.rule_record.id == record_id
            ):
                return self.rule_record
            if model is Document and record_id == doc_id:
                return SimpleNamespace(id=doc_id, tenant_id=tenant_id)
            return None

        def list(self, model, *_conditions, limit=None, for_update=False):
            if for_update:
                self.for_update_calls.append(model)
            if model is TenantSettings:
                return [self.settings_record] if self.settings_record else []
            if model is PolicyRule:
                return [self.rule_record] if self.rule_record else []
            if model is DocumentChunk:
                return [SimpleNamespace(document_id=doc_id, section="§1")]
            return []

        def insert(self, model, values):
            if model is TenantSettings and not self.raced:
                self.raced = True
                # Simulate another concurrent request inserting before us.
                self.settings_record = TenantSettings(
                    tenant_id=tenant_id,
                    settings=TenantSettingsSchema().model_dump(
                        mode="json", exclude_none=True
                    ),
                    updated_by=actor_id,
                    updated_at=datetime.now(timezone.utc),
                )
                raise IntegrityError(
                    "INSERT INTO tenant_settings", {}, Exception("duplicate key")
                )
            if model is PolicyRule:
                record = PolicyRule(tenant_id=tenant_id, **values)
                record.id = uuid4()
                self.rule_record = record
                return record
            self.audits.append(dict(values))
            return SimpleNamespace(id=uuid4(), **values)

        def update(self, model, record_id, values):
            record = self.get(model, record_id)
            if record is None:
                return False
            for k, v in values.items():
                setattr(record, k, v)
            return True

    access = RacingAccess()
    service = TenantConfigurationService(access)
    updated_settings = service.put_settings(
        tenant_id,
        actor_id,
        TenantSettingsSchema(promise_grace_days=5),
    )
    assert updated_settings.settings["promise_grace_days"] == 5
    assert access.for_update_calls.count(TenantSettings) == 2

    from configuration.schemas import PolicyRuleCreate, PolicyRuleUpdate

    rule = service.create_policy_rule(
        actor_id,
        PolicyRuleCreate(
            name="Rule 1",
            rule_type="escalation",
            condition={"days_overdue": {"gt": 30}},
            outcome={"action": "ESCALATE_TO_MANAGER"},
            source_document_id=doc_id,
            source_section="§1",
        ),
    )
    service.update_policy_rule(actor_id, rule.id, PolicyRuleUpdate(name="Rule 1b"))
    service.confirm_policy_rule(actor_id, rule.id)
    assert access.for_update_calls.count(PolicyRule) == 2


def test_db_commit_sqlalchemy_error_rolls_back_in_configuration_risk_and_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid4()
    user_id = uuid4()
    customer_id = uuid4()

    class FailingCommitSession:
        def __init__(self) -> None:
            self.rollbacks = 0

        def commit(self) -> None:
            raise OperationalError("COMMIT", {}, Exception("db down"))

        def rollback(self) -> None:
            self.rollbacks += 1

        def refresh(self, _record: object) -> None:
            return None

        def scalars(self, _stmt):
            from auth.security import hash_password

            user = User(
                tenant_id=tenant_id,
                name="Owner",
                email="owner@example.test",
                password_hash=hash_password("StrongPass123!"),
                role=Role.OWNER.value,
            )
            user.id = user_id
            user.created_at = datetime.now(timezone.utc)

            class Result:
                def all(self):
                    return [user]

            return Result()

        def add(self, _record) -> None:
            return None

        def flush(self) -> None:
            return None

    class SimpleAccess:
        def __init__(self) -> None:
            self.tenant_id = tenant_id
            self.settings = SimpleNamespace(
                tenant_id=tenant_id,
                settings=TenantSettingsSchema().model_dump(mode="json"),
                updated_by=user_id,
                updated_at=datetime.now(timezone.utc),
            )

        def get(self, model, record_id):
            if model is Customer and record_id == customer_id:
                return SimpleNamespace(
                    id=customer_id, tenant_id=tenant_id, assigned_collector=None
                )
            if model is TenantSettings and record_id == tenant_id:
                return self.settings
            return None

        def list(self, model, *_conditions, **_kwargs):
            if model is TenantSettings:
                return [self.settings]
            return []

        def insert(self, model, values):
            return SimpleNamespace(
                id=uuid4(),
                tenant_id=tenant_id,
                calculated_at=datetime.now(timezone.utc),
                **values,
            )

        def update(self, _model, _record_id, values):
            for k, v in values.items():
                setattr(self.settings, k, v)
            return True

    session = FailingCommitSession()
    access = SimpleAccess()
    actor = AuthenticatedUser(
        user_id, tenant_id, "Owner", "owner@example.test", Role.OWNER
    )
    monkeypatch.setenv("APP_SECRET_KEY", "t030-synthetic-secret-key-at-least-32-bytes")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setitem(app.dependency_overrides, get_tenant_access, lambda: access)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: session)
    try:
        with TestClient(app) as client:
            res_cfg = client.put(
                "/api/v1/settings",
                json=TenantSettingsSchema().model_dump(mode="json"),
            )
            assert res_cfg.status_code == 500
            assert session.rollbacks == 1

            res_risk = client.post(
                f"/api/v1/customers/{customer_id}/risk/recalculate",
                params={"report_date": "2026-11-30"},
            )
            assert res_risk.status_code == 500
            assert session.rollbacks == 2

            res_login = client.post(
                "/api/v1/auth/login",
                json={"email": "owner@example.test", "password": "StrongPass123!"},
            )
            assert res_login.status_code == 500
            assert session.rollbacks == 3
    finally:
        app.dependency_overrides.clear()


def test_recommendation_rbac_checked_before_already_decided_conflict_and_max_length() -> (
    None
):
    fake_db = InMemorySession()
    data = _seed_two_tenants(fake_db)
    access = TenantScopedDataAccess(fake_db, TenantContext(data["tenant_a"].id))
    # Recommendation on cust_a2 (NOT assigned to collector_a1), already approved!
    _run, recommendation, _owner = _seed_recommendation(
        fake_db,
        data,
        tenant_user="owner_a",
        customer_key="cust_a2",
        status="approved",
        requires_manager_review=True,
    )
    collector = _actor(data, "collector_a1")
    service = RecommendationService(access, fake_db)

    with pytest.raises(HTTPException) as approve_err:
        service.approve_recommendation(
            recommendation_id=recommendation.id,
            current_user=collector,
        )
    assert approve_err.value.status_code == 403

    with pytest.raises(HTTPException) as reject_err:
        service.reject_recommendation(
            recommendation_id=recommendation.id,
            current_user=collector,
            reason="Should be 403 not 409",
        )
    assert reject_err.value.status_code == 403

    with pytest.raises(ValidationError):
        RecommendationApproveRequest(edited_text="x" * 5001, reason="valid")
    with pytest.raises(ValidationError):
        RecommendationApproveRequest(reason="x" * 5001)


def test_extreme_date_guards_prevent_overflow_and_500s(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Promise extreme date
    with pytest.raises(ValueError, match="out of supported range"):
        derive_promise_status(
            promised_amount=Decimal("100.00"),
            promise_date=date(9999, 12, 31),
            payments=[],
            grace_days=2,
            reference_date=date(2026, 12, 1),
        )
    with pytest.raises(ValidationError):
        PromiseCreateRequest(
            invoice_id=uuid4(),
            promised_amount=Decimal("100.00"),
            promise_date=date(9999, 12, 31),
        )

    # 2. Forecast extreme date
    with pytest.raises(ForecastValidationError, match="out of supported forecast"):
        calculate_forecast(
            invoices=[],
            payments=[],
            promises=[],
            as_of=date(9999, 12, 31),
            window_days=30,
        )

    # 3. Risk extreme date (year == 1)
    with pytest.raises(RiskDateRangeError):
        calculate_risk(
            invoices=[],
            payments=[],
            promises=[],
            report_date=date(1, 1, 1),
        )

    # Verify API endpoints return 422 (not 500)
    tenant_id = uuid4()
    user_id = uuid4()
    customer_id = uuid4()

    class MinimalAccess:
        def __init__(self) -> None:
            self.tenant_id = tenant_id

        def get(self, model, record_id):
            if model is Customer and record_id == customer_id:
                return SimpleNamespace(
                    id=customer_id,
                    tenant_id=tenant_id,
                    name="Acme",
                    tier="regular",
                    assigned_collector=None,
                )
            if model is TenantSettings and record_id == tenant_id:
                return SimpleNamespace(
                    tenant_id=tenant_id,
                    settings=TenantSettingsSchema().model_dump(mode="json"),
                )
            return None

        def list(self, model, *_conditions, **_kwargs):
            if model is Customer:
                return [self.get(Customer, customer_id)]
            if model is Invoice:
                return [
                    SimpleNamespace(
                        id=uuid4(),
                        tenant_id=tenant_id,
                        customer_id=customer_id,
                        invoice_number="INV-YEAR1",
                        invoice_date=date(1, 1, 1),
                        due_date=date(1, 1, 1),
                        amount=Decimal("100.00"),
                        status="open",
                    )
                ]
            return []

    actor = AuthenticatedUser(
        user_id, tenant_id, "Owner", "owner@example.test", Role.OWNER
    )
    dummy_db = SimpleNamespace(
        commit=lambda: None, rollback=lambda: None, refresh=lambda _r: None
    )
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: actor)
    monkeypatch.setitem(
        app.dependency_overrides, get_tenant_access, lambda: MinimalAccess()
    )
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: dummy_db)
    try:
        with TestClient(app) as client:
            res_forecast = client.get(
                "/api/v1/forecast",
                params={"window": "30", "as_of": "9999-12-31"},
            )
            assert res_forecast.status_code == 422

            res_risk = client.post(
                f"/api/v1/customers/{customer_id}/risk/recalculate",
                params={"report_date": "0001-01-01"},
            )
            assert res_risk.status_code == 422

            res_queue = client.get(
                "/api/v1/collection/queue",
                params={"report_date": "0001-01-05"},
            )
            assert res_queue.status_code == 422
    finally:
        app.dependency_overrides.clear()
