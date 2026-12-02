from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from auth.dependencies import AuthenticatedUser, get_current_user, get_tenant_access
from auth.permissions import Role
from configuration.schemas import TenantSettingsSchema
from db.models import (
    Customer,
    CustomerNote,
    DraftVersion,
    Invoice,
    Payment,
    PromiseToPay,
    Recommendation,
    TenantSettings,
)
from db.session import get_db
from main import app

REPORT_DATE = date(2026, 12, 2)


class PriorityAccessStub:
    def __init__(self, tenant_id: UUID) -> None:
        self.tenant_id = tenant_id
        self.records: dict[type[object], list[object]] = {}

    def get(self, model: type[object], record_id: UUID) -> object | None:
        return next(
            (
                record
                for record in self.records.get(model, [])
                if getattr(record, "id", getattr(record, "tenant_id", None))
                == record_id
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
            if condition.operator.__name__ == "in_op":
                records = [
                    record
                    for record in records
                    if getattr(record, field_name) in expected
                ]
            else:
                records = [
                    record
                    for record in records
                    if getattr(record, field_name) == expected
                ]
        return records[:limit] if limit is not None else records


@pytest.fixture
def priority_client(monkeypatch: pytest.MonkeyPatch):
    tenant_id = uuid4()
    user_id = uuid4()
    access = PriorityAccessStub(tenant_id)
    role = {"value": Role.OWNER}
    assigned = _customer(tenant_id, user_id, "Assigned")
    unassigned = _customer(tenant_id, None, "Unassigned")
    disputed_only = _customer(tenant_id, user_id, "Disputed only")
    foreign = _customer(uuid4(), None, "Foreign")
    access.records[Customer] = [assigned, unassigned, disputed_only, foreign]
    access.records[TenantSettings] = [
        SimpleNamespace(
            id=tenant_id,
            tenant_id=tenant_id,
            settings=TenantSettingsSchema().model_dump(mode="json"),
        )
    ]

    assigned_invoice = _invoice(
        tenant_id,
        assigned.id,
        "A-OPEN",
        Decimal("100"),
        REPORT_DATE - timedelta(days=1),
    )
    assigned_disputed = _invoice(
        tenant_id,
        assigned.id,
        "A-DISPUTED",
        Decimal("1000"),
        REPORT_DATE - timedelta(days=30),
        status="disputed",
    )
    unassigned_invoice = _invoice(
        tenant_id,
        unassigned.id,
        "B-OPEN",
        Decimal("200"),
        REPORT_DATE - timedelta(days=1),
    )
    disputed_invoice = _invoice(
        tenant_id,
        disputed_only.id,
        "C-DISPUTED",
        Decimal("1000"),
        REPORT_DATE - timedelta(days=90),
        status="disputed",
    )
    foreign_invoice = _invoice(
        foreign.tenant_id,
        foreign.id,
        "FOREIGN",
        Decimal("500"),
        REPORT_DATE - timedelta(days=60),
    )
    access.records[Invoice] = [
        assigned_invoice,
        assigned_disputed,
        unassigned_invoice,
        disputed_invoice,
        foreign_invoice,
    ]
    access.records[Payment] = []
    access.records[PromiseToPay] = [
        SimpleNamespace(
            id=uuid4(),
            tenant_id=tenant_id,
            customer_id=assigned.id,
            invoice_id=assigned_disputed.id,
            promised_amount=Decimal("100"),
            promise_date=REPORT_DATE + timedelta(days=2),
            status="pending",
            created_at=_at(REPORT_DATE),
            resolved_at=None,
            deleted_at=None,
        )
    ]
    access.records[CustomerNote] = [
        SimpleNamespace(
            id=uuid4(),
            tenant_id=tenant_id,
            customer_id=assigned.id,
            note_type="call_outcome",
            created_at=_at(REPORT_DATE),
            deleted_at=None,
        ),
        SimpleNamespace(
            id=uuid4(),
            tenant_id=tenant_id,
            customer_id=unassigned.id,
            note_type="collector",
            created_at=_at(REPORT_DATE),
            deleted_at=None,
        ),
    ]
    access.records[Recommendation] = []
    access.records[DraftVersion] = []

    def current_user() -> AuthenticatedUser:
        return AuthenticatedUser(
            id=user_id,
            tenant_id=tenant_id,
            name="Synthetic User",
            email="user@example.test",
            role=role["value"],
        )

    monkeypatch.setitem(app.dependency_overrides, get_current_user, current_user)
    monkeypatch.setitem(app.dependency_overrides, get_tenant_access, lambda: access)
    monkeypatch.setitem(app.dependency_overrides, get_db, lambda: object())
    with TestClient(app) as client:
        yield client, access, role, assigned, unassigned
    app.dependency_overrides.clear()


def test_collector_queue_is_assignment_scoped_and_excludes_disputes(
    priority_client,
) -> None:
    client, _access, role, assigned, _unassigned = priority_client
    role["value"] = Role.COLLECTOR

    response = client.get(
        "/api/v1/collection/queue",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["report_date"] == REPORT_DATE.isoformat()
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["customer_id"] == str(assigned.id)
    assert item["overdue_exposure"] == "100"
    assert item["max_days_overdue"] == 1
    assert item["urgency_multiplier"] == "1.0"
    assert item["urgency_reasons"] == ["default"]
    assert item["suggested_action"] == "WHATSAPP"
    assert item["priority"] == 100


def test_manager_queue_is_tenant_scoped_and_normalized_to_visible_accounts(
    priority_client,
) -> None:
    client, _access, _role, assigned, unassigned = priority_client

    response = client.get(
        "/api/v1/collection/queue",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert [item["customer_id"] for item in items] == [
        str(unassigned.id),
        str(assigned.id),
    ]
    assert [item["priority"] for item in items] == [100, 50]


def test_approved_message_draft_counts_as_a_recorded_contact(priority_client) -> None:
    client, access, role, assigned, _unassigned = priority_client
    role["value"] = Role.COLLECTOR
    recommendation_id = uuid4()
    access.records[Recommendation].append(
        SimpleNamespace(
            id=recommendation_id,
            tenant_id=access.tenant_id,
            customer_id=assigned.id,
            action="EMAIL",
            status="approved",
            decided_at=_at(REPORT_DATE),
        )
    )
    access.records[DraftVersion].append(
        SimpleNamespace(
            id=uuid4(),
            tenant_id=access.tenant_id,
            recommendation_id=recommendation_id,
            created_at=_at(REPORT_DATE),
        )
    )
    access.records[CustomerNote] = [
        note for note in access.records[CustomerNote] if note.customer_id != assigned.id
    ]

    response = client.get(
        "/api/v1/collection/queue",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["urgency_multiplier"] == "1.0"
    assert item["urgency_reasons"] == ["default"]


def test_non_disputed_pending_promise_drives_wait_and_upcoming_urgency(
    priority_client,
) -> None:
    client, access, role, assigned, _unassigned = priority_client
    role["value"] = Role.COLLECTOR
    invoice = next(
        invoice
        for invoice in access.records[Invoice]
        if invoice.customer_id == assigned.id and invoice.status == "open"
    )
    access.records[PromiseToPay].append(
        _promise(
            access.tenant_id,
            assigned.id,
            invoice.id,
            REPORT_DATE,
            REPORT_DATE + timedelta(days=2),
        )
    )

    response = client.get(
        "/api/v1/collection/queue",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["urgency_multiplier"] == "1.5"
    assert item["urgency_reasons"] == ["promise_due_soon"]
    assert item["suggested_action"] == "WAIT"


def test_recently_broken_promise_uses_grace_boundary_date(priority_client) -> None:
    client, access, role, assigned, _unassigned = priority_client
    role["value"] = Role.COLLECTOR
    invoice = next(
        invoice
        for invoice in access.records[Invoice]
        if invoice.customer_id == assigned.id and invoice.status == "open"
    )
    access.records[PromiseToPay].append(
        _promise(
            access.tenant_id,
            assigned.id,
            invoice.id,
            REPORT_DATE - timedelta(days=10),
            REPORT_DATE - timedelta(days=9),
        )
    )

    response = client.get(
        "/api/v1/collection/queue",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["urgency_multiplier"] == "2.0"
    assert item["urgency_reasons"] == ["broken_promise_recent"]


def test_action_and_manager_review_use_configured_trigger_extremes(
    priority_client,
) -> None:
    client, access, role, assigned, _unassigned = priority_client
    role["value"] = Role.COLLECTOR
    settings = access.records[TenantSettings][0]
    settings.settings["escalation_trigger_days"] = [2, 3, 40]
    invoice = next(
        invoice
        for invoice in access.records[Invoice]
        if invoice.customer_id == assigned.id and invoice.status == "open"
    )
    invoice.due_date = REPORT_DATE - timedelta(days=40)

    response = client.get(
        "/api/v1/collection/queue",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["urgency_multiplier"] == "2.0"
    assert item["suggested_action"] == "ESCALATE_TO_MANAGER"
    assert item["requires_manager_review"] is True


def test_future_payment_is_ignored_before_relationship_validation(
    priority_client,
) -> None:
    client, access, role, assigned, _unassigned = priority_client
    role["value"] = Role.COLLECTOR
    access.records[Payment].append(
        SimpleNamespace(
            id=uuid4(),
            tenant_id=access.tenant_id,
            customer_id=assigned.id,
            invoice_id=uuid4(),
            payment_date=REPORT_DATE + timedelta(days=1),
            amount=Decimal("0"),
        )
    )

    response = client.get(
        "/api/v1/collection/queue",
        params={"report_date": REPORT_DATE.isoformat()},
    )

    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["overdue_exposure"] == "100"


def _customer(
    tenant_id: UUID,
    assigned_collector: UUID | None,
    name: str,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        name=name,
        tier="regular",
        preferred_channel=None,
        assigned_collector=assigned_collector,
    )


def _promise(
    tenant_id: UUID,
    customer_id: UUID,
    invoice_id: UUID,
    created_date: date,
    promise_date: date,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        promised_amount=Decimal("50"),
        promise_date=promise_date,
        status="pending",
        created_at=_at(created_date),
        resolved_at=None,
        deleted_at=None,
    )


def _invoice(
    tenant_id: UUID,
    customer_id: UUID,
    invoice_number: str,
    amount: Decimal,
    due_date: date,
    *,
    status: str = "open",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=tenant_id,
        customer_id=customer_id,
        invoice_number=invoice_number,
        invoice_date=REPORT_DATE - timedelta(days=90),
        due_date=due_date,
        amount=amount,
        paid_amount=Decimal("0"),
        status=status,
    )


def _at(value: date) -> datetime:
    return datetime.combine(value, time.min, tzinfo=timezone.utc)
