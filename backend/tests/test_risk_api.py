from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from auth.dependencies import (
    AuthenticatedUser,
    get_current_user,
    get_tenant_access,
)
from auth.permissions import Role
from configuration.schemas import TenantSettingsSchema
from db.models import (
    Customer,
    Invoice,
    Payment,
    PromiseToPay,
    RiskScore,
    TenantSettings,
)
from db.session import get_db
from main import app


class RiskAccessStub:
    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id
        self.records: dict[type[object], list[object]] = {}

    def get(self, model: type[object], record_id: UUID) -> object | None:
        return next(
            (
                record
                for record in self.records.get(model, [])
                if getattr(record, "id", None) == record_id
                and getattr(record, "tenant_id", None) == self.tenant_id
            ),
            None,
        )

    def list(
        self,
        model: type[object],
        *conditions: object,
        limit: int | None = None,
    ) -> list[object]:
        records = [
            record
            for record in self.records.get(model, [])
            if getattr(record, "tenant_id", None) == self.tenant_id
        ]
        for condition in conditions:
            field_name = condition.left.key
            expected = condition.right.value
            records = [
                record for record in records if getattr(record, field_name) == expected
            ]
        return records[:limit] if limit is not None else records

    def insert(self, model: type[object], values: dict[str, object]) -> object:
        record = model(**values, tenant_id=self.tenant_id)
        record.id = uuid4()
        if isinstance(record, RiskScore):
            record.calculated_at = datetime.now(timezone.utc)
        self.records.setdefault(model, []).append(record)
        return record


class SessionStub:
    def __init__(self) -> None:
        self.commits = 0

    def commit(self) -> None:
        self.commits += 1

    def refresh(self, _record: object) -> None:
        return None


@pytest.fixture
def risk_client(monkeypatch: pytest.MonkeyPatch):
    tenant_id = uuid4()
    user_id = uuid4()
    customer_id = uuid4()
    access = RiskAccessStub(tenant_id)
    session = SessionStub()
    user = {"role": Role.OWNER}
    customer = SimpleNamespace(
        id=customer_id,
        tenant_id=tenant_id,
        assigned_collector=user_id,
    )
    access.records[Customer] = [customer]
    access.records[TenantSettings] = [
        SimpleNamespace(
            id=tenant_id,
            tenant_id=tenant_id,
            settings=TenantSettingsSchema().model_dump(mode="json"),
        )
    ]
    access.records[Invoice] = [
        SimpleNamespace(
            id=uuid4(),
            tenant_id=tenant_id,
            customer_id=customer_id,
            invoice_number="OVERDUE-1",
            invoice_date=date(2026, 1, 1),
            due_date=date(2026, 10, 1),
            amount=Decimal("100"),
            status="open",
        )
    ]
    access.records[Payment] = []
    access.records[PromiseToPay] = []

    def current_user() -> AuthenticatedUser:
        return AuthenticatedUser(
            id=user_id,
            tenant_id=tenant_id,
            name="Synthetic Owner",
            email="owner@example.test",
            role=user["role"],
        )

    monkeypatch.setitem(app.dependency_overrides, get_current_user, current_user)
    monkeypatch.setitem(app.dependency_overrides, get_tenant_access, lambda: access)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: session)
    with TestClient(app) as client:
        yield client, access, user, customer_id, session
    app.dependency_overrides.clear()


@pytest.mark.parametrize("role", [Role.OWNER, Role.FINANCE_MANAGER])
def test_managers_can_get_and_recalculate_risk_for_tenant_customers(
    risk_client,
    role: Role,
) -> None:
    client, access, user, customer_id, session = risk_client
    user["role"] = role
    access.records[Customer][0].assigned_collector = None
    live_initial = client.get(f"/api/v1/customers/{customer_id}/risk")
    assert live_initial.status_code == 200, live_initial.text
    live_body = live_initial.json()
    assert live_body["id"] is None
    assert live_body["is_live"] is True
    assert session.commits == 0

    response = client.post(
        f"/api/v1/customers/{customer_id}/risk/recalculate",
        params={"report_date": "2026-11-30"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["score"] == 60
    assert body["level"] == "MEDIUM"
    assert sum(factor["points"] for factor in body["factors"]) == body["score"]
    assert session.commits == 1

    stored = access.records[RiskScore][0]
    assert stored.tenant_id == access.tenant_id
    assert stored.customer_id == customer_id

    fetched = client.get(f"/api/v1/customers/{customer_id}/risk")
    assert fetched.status_code == 200
    assert fetched.json() == body


def test_collector_can_read_assigned_score_but_cannot_recalculate(risk_client) -> None:
    client, access, user, customer_id, _session = risk_client
    user["role"] = Role.COLLECTOR
    access.insert(
        RiskScore,
        {
            "customer_id": customer_id,
            "score": 42,
            "level": "MEDIUM",
            "factors": {
                "days_overdue": {"points": 10, "detail": "assigned account"},
            },
        },
    )

    get_response = client.get(f"/api/v1/customers/{customer_id}/risk")
    post_response = client.post(
        f"/api/v1/customers/{customer_id}/risk/recalculate",
        params={"report_date": "2026-11-30"},
    )

    assert get_response.status_code == 200
    assert get_response.json()["score"] == 42
    assert post_response.status_code == 403
    assert post_response.json()["detail"] == "Insufficient role permissions."
    assert len(access.records[RiskScore]) == 1


def test_collector_cannot_read_unassigned_customer_risk(risk_client) -> None:
    client, access, user, customer_id, _session = risk_client
    customer = access.records[Customer][0]
    customer.assigned_collector = uuid4()
    user["role"] = Role.COLLECTOR
    access.insert(
        RiskScore,
        {
            "customer_id": customer_id,
            "score": 42,
            "level": "MEDIUM",
            "factors": {
                "days_overdue": {"points": 10, "detail": "unassigned account"},
            },
        },
    )

    response = client.get(f"/api/v1/customers/{customer_id}/risk")

    assert response.status_code == 403


def test_cross_tenant_customer_risk_is_not_visible_or_recalculable(
    risk_client,
) -> None:
    client, access, _user, _customer_id, session = risk_client
    other_tenant_customer_id = uuid4()
    other_tenant_id = uuid4()
    access.records[Customer].append(
        SimpleNamespace(
            id=other_tenant_customer_id,
            tenant_id=other_tenant_id,
            assigned_collector=None,
        )
    )
    access.records.setdefault(RiskScore, []).append(
        SimpleNamespace(
            id=uuid4(),
            tenant_id=other_tenant_id,
            customer_id=other_tenant_customer_id,
            score=99,
            level="CRITICAL",
            factors={"secret": {"points": 99, "detail": "other tenant"}},
            calculated_at=datetime.now(timezone.utc),
        )
    )

    get_response = client.get(f"/api/v1/customers/{other_tenant_customer_id}/risk")
    post_response = client.post(
        f"/api/v1/customers/{other_tenant_customer_id}/risk/recalculate",
        params={"report_date": "2026-11-30"},
    )

    assert get_response.status_code == 404
    assert "secret" not in get_response.text
    assert post_response.status_code == 404
    assert "secret" not in post_response.text
    assert len(access.records[RiskScore]) == 1
    assert session.commits == 0


def test_recalculation_uses_risk_weights_from_tenant_settings(risk_client) -> None:
    client, access, _user, customer_id, _session = risk_client
    settings = access.records[TenantSettings][0]
    settings.settings["risk_weights"] = {
        "days_overdue": 40,
        "historical_payment_delay": 20,
        "broken_promises": 20,
        "recent_payment_behavior": 20,
    }

    response = client.post(
        f"/api/v1/customers/{customer_id}/risk/recalculate",
        params={"report_date": "2026-11-30"},
    )

    assert response.status_code == 200, response.text
    factors = {factor["factor"]: factor for factor in response.json()["factors"]}
    assert factors["days_overdue"]["points"] == 40
