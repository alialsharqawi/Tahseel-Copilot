from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import services.domain_tools as domain_tools
from auth.permissions import Role
from services.domain_tools import register_domain_tools
from services.tool_registry import (
    REJECT_HANDLER_ERROR,
    REJECT_INVALID_INPUT,
    ToolContext,
    ToolRegistry,
)


def _context() -> tuple[ToolContext, SimpleNamespace]:
    tenant_id = uuid4()
    access = SimpleNamespace(
        tenant_id=tenant_id,
        get=lambda *_args, **_kwargs: None,
        list=lambda *_args, **_kwargs: [],
    )
    user = SimpleNamespace(id=uuid4(), tenant_id=tenant_id, role=Role.OWNER)
    return (
        ToolContext(access=access, user=user, agent_run_id=uuid4()),
        access,
    )


def test_registers_all_six_read_only_domain_tools() -> None:
    registry = ToolRegistry()
    register_domain_tools(registry)

    assert set(registry.names()) >= {
        "get_receivables",
        "calculate_risk",
        "calculate_priority",
        "get_customer_history",
        "get_portfolio_kpis",
        "forecast_cash",
    }
    for name in registry.names():
        tool = registry.get(name)
        assert tool is not None
        assert tool.read_only is True
        assert isinstance(tool.input_schema, dict)
        assert isinstance(tool.output_schema, dict)


def test_every_financial_tool_requires_an_explicit_report_date() -> None:
    context, _ = _context()
    registry = ToolRegistry()
    register_domain_tools(registry)
    calls = [
        ("get_receivables", {"customer_id": str(uuid4())}),
        ("calculate_risk", {"customer_id": str(uuid4())}),
        ("calculate_priority", {"customer_id": str(uuid4())}),
        ("get_customer_history", {"customer_id": str(uuid4())}),
        ("get_portfolio_kpis", {"window_days": 30}),
        ("forecast_cash", {"window_days": 7}),
    ]
    for name, arguments in calls:
        outcome = asyncio.run(
            registry.dispatch(
                name,
                arguments,
                context,
                tool_call_id=f"missing-date-{name}",
            )
        )
        assert outcome.success is False
        assert outcome.rejected_reason == REJECT_INVALID_INPUT


def test_receivables_passes_through_aging_metadata(monkeypatch) -> None:
    context, _ = _context()
    customer_id = uuid4()
    report_date = date(2026, 12, 4)
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(id=customer_id),
    )
    monkeypatch.setattr(
        domain_tools,
        "_load_customer_inputs",
        lambda *_args: ([], []),
    )
    monkeypatch.setattr(
        domain_tools,
        "calculate_receivables",
        lambda **_kwargs: SimpleNamespace(
            report_date=report_date,
            total_outstanding=Decimal("125.50"),
            overdue_amount=Decimal("100.50"),
            overdue_ratio=Decimal("0.8"),
            disputed_outstanding=Decimal("20.25"),
            adbt=Decimal("-2.00"),
            aging=SimpleNamespace(
                bucket_definitions=((1, 30), (31, 60), (61, 90), (91, None)),
                buckets={
                    "Current": Decimal("25"),
                    "1-30": Decimal("30"),
                    "31-60": Decimal("20"),
                    "61-90": Decimal("10"),
                    "Over 90": Decimal("40.50"),
                },
                disputed_subtotal={
                    "Current": Decimal("0"),
                    "1-30": Decimal("5"),
                    "31-60": Decimal("7"),
                    "61-90": Decimal("3"),
                    "Over 90": Decimal("5.25"),
                },
            ),
            invoice_results=(),
        ),
    )

    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "get_receivables",
            {"customer_id": str(customer_id), "report_date": "2026-12-04"},
            context,
            tool_call_id="receivables-1",
        )
    )

    assert outcome.success is True
    assert outcome.result["aging"]["buckets"][0]["key"] == "Current"
    assert outcome.result["aging"]["buckets"][-1]["disputed"] == "5.25"
    assert outcome.result["aging"]["bucket_definitions"][-1] == {
        "lower_day": 91,
        "upper_day": None,
    }


def test_receivables_bounds_invoice_details_without_truncating_totals(
    monkeypatch,
) -> None:
    context, _ = _context()
    customer_id = uuid4()
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(id=customer_id),
    )
    monkeypatch.setattr(domain_tools, "_load_customer_inputs", lambda *_args: ([], []))
    bucket_names = ("Current", "1-30", "31-60", "61-90", "Over 90")
    monkeypatch.setattr(
        domain_tools,
        "calculate_receivables",
        lambda **_kwargs: SimpleNamespace(
            total_outstanding=Decimal("125.00"),
            overdue_amount=Decimal("0"),
            overdue_ratio=Decimal("0"),
            disputed_outstanding=Decimal("0"),
            adbt=None,
            aging=SimpleNamespace(
                bucket_definitions=((1, 30), (31, 60), (61, 90), (91, None)),
                buckets=dict.fromkeys(bucket_names, Decimal("0")),
                disputed_subtotal=dict.fromkeys(bucket_names, Decimal("0")),
            ),
            invoice_results=tuple(
                SimpleNamespace(
                    customer_id=str(customer_id),
                    invoice_number=f"INV-{index}",
                    balance=Decimal("1.25"),
                    credit_balance=Decimal("0"),
                    disputed=False,
                    days_overdue=None,
                    final_settlement_date=None,
                )
                for index in range(domain_tools.MAX_TOOL_OUTPUT_ROWS + 3)
            ),
        ),
    )
    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "get_receivables",
            {"customer_id": str(customer_id), "report_date": "2026-12-05"},
            context,
            tool_call_id="bounded-receivables",
        )
    )
    assert outcome.success is True
    assert outcome.result["total_outstanding"] == "125.00"
    assert len(outcome.result["invoices"]) == domain_tools.MAX_TOOL_OUTPUT_ROWS
    assert outcome.result["invoice_details_truncated"] is True


def test_risk_tool_calls_existing_risk_engine(monkeypatch) -> None:
    context, _ = _context()
    customer_id = uuid4()
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(id=customer_id),
    )
    seen = {}

    def risk(access, actual_customer_id, report_date):
        seen.update(
            access=access,
            customer_id=actual_customer_id,
            report_date=report_date,
        )
        return SimpleNamespace(
            score=72,
            level="HIGH",
            factors=(
                SimpleNamespace(factor="broken_promises", points=25, detail="2 broken"),
            ),
        )

    monkeypatch.setattr(domain_tools, "calculate_customer_risk", risk)
    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "calculate_risk",
            {"customer_id": str(customer_id), "report_date": "2026-12-04"},
            context,
            tool_call_id="risk-1",
        )
    )

    assert outcome.success is True
    assert seen["customer_id"] == customer_id
    assert outcome.result["score"] == 72
    assert outcome.result["factors"][0]["factor"] == "broken_promises"


def test_kpi_preserves_null_dso_and_opening_assumption(monkeypatch) -> None:
    context, _ = _context()
    monkeypatch.setattr(
        domain_tools,
        "_load_portfolio_inputs",
        lambda *_args: ([], [], []),
    )
    monkeypatch.setattr(
        domain_tools,
        "calculate_receivables",
        lambda **_kwargs: SimpleNamespace(
            total_outstanding=Decimal("0"),
            overdue_amount=Decimal("0"),
            overdue_ratio=None,
            disputed_outstanding=Decimal("0"),
            adbt=None,
            dso=SimpleNamespace(
                dso=None,
                opening_ar_assumed=True,
                credit_sales=Decimal("0"),
                average_ar=Decimal("0"),
                days_in_period=30,
            ),
            aging=SimpleNamespace(
                report_date=date(2026, 12, 4),
                bucket_definitions=((1, 30), (31, 60), (61, 90), (91, None)),
                buckets={
                    "Current": Decimal("0"),
                    "1-30": Decimal("0"),
                    "31-60": Decimal("0"),
                    "61-90": Decimal("0"),
                    "Over 90": Decimal("0"),
                },
                disputed_subtotal={
                    "Current": Decimal("0"),
                    "1-30": Decimal("0"),
                    "31-60": Decimal("0"),
                    "61-90": Decimal("0"),
                    "Over 90": Decimal("0"),
                },
            ),
        ),
    )
    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "get_portfolio_kpis",
            {"window_days": 30, "as_of": "2026-12-04"},
            context,
            tool_call_id="kpi-1",
        )
    )

    assert outcome.success is True
    assert outcome.result["dso"]["value"] is None
    assert outcome.result["dso"]["opening_ar_assumed"] is True
    assert outcome.result["dso"]["null_reason"] == "zero_credit_sales"


def test_forecast_tool_passes_existing_engine_result(monkeypatch) -> None:
    context, _ = _context()
    monkeypatch.setattr(
        domain_tools,
        "_load_portfolio_inputs",
        lambda *_args: ([], [], []),
    )
    monkeypatch.setattr(
        domain_tools,
        "calculate_forecast",
        lambda **kwargs: SimpleNamespace(
            as_of=kwargs["as_of"],
            window_days=kwargs["window_days"],
            window_start=kwargs["as_of"],
            window_end=date(2026, 12, 11),
            availability="available",
            low=Decimal("100"),
            expected=Decimal("150"),
            high=Decimal("200"),
            confidence="medium",
            excluded_disputed_amount=Decimal("25"),
            unforecasted_amount=Decimal("10"),
            unavailable_reason=None,
            forecasted_invoice_keys=tuple(
                ("CUS", f"INV-{index}")
                for index in range(domain_tools.MAX_TOOL_OUTPUT_ROWS + 3)
            ),
        ),
    )
    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "forecast_cash",
            {"window_days": 7, "as_of": "2026-12-04"},
            context,
            tool_call_id="forecast-1",
        )
    )

    assert outcome.success is True
    assert outcome.result["window_days"] == 7
    assert outcome.result["expected"] == "150"
    assert outcome.result["unavailable_reason"] is None
    assert (
        len(outcome.result["forecasted_invoice_keys"])
        == domain_tools.MAX_TOOL_OUTPUT_ROWS
    )
    assert outcome.result["forecasted_invoice_keys_truncated"] is True


def test_priority_tool_preserves_queue_order_and_values(monkeypatch) -> None:
    context, _ = _context()
    customer_id = uuid4()
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(id=customer_id),
    )
    monkeypatch.setattr(
        domain_tools,
        "list_accessible_customers",
        lambda *_args: [SimpleNamespace(id=customer_id)],
    )
    monkeypatch.setattr(
        domain_tools,
        "calculate_collection_queue",
        lambda *_args: (
            SimpleNamespace(
                customer_id=customer_id,
                customer_name="Synthetic Customer",
                tier="regular",
                risk_score=64,
                risk_level="HIGH",
                overdue_exposure=Decimal("1250.25"),
                max_days_overdue=47,
                urgency_multiplier=Decimal("1.5"),
                urgency_reasons=("follow_up_overdue",),
                priority=87,
                suggested_action="CALL",
                requires_manager_review=True,
                raw_priority=Decimal("1250"),
            ),
        ),
    )
    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "calculate_priority",
            {"customer_id": str(customer_id), "report_date": "2026-12-04"},
            context,
            tool_call_id="priority-1",
        )
    )

    assert outcome.success is True
    assert outcome.result["available"] is True
    assert outcome.result["item"]["priority"] == 87
    assert outcome.result["item"]["overdue_exposure"] == "1250.25"


def test_history_tool_is_tenant_scoped_and_read_only(monkeypatch) -> None:
    context, access = _context()
    customer_id = uuid4()
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(
            id=customer_id,
            tier="strategic",
            sales_rep="Synthetic sales representative",
        ),
    )

    def fail_mutation(*_args, **_kwargs):
        raise AssertionError("history tools must not mutate data")

    access.insert = fail_mutation
    access.update = fail_mutation
    access.delete = fail_mutation
    access.soft_delete = fail_mutation

    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "get_customer_history",
            {"customer_id": str(customer_id), "report_date": "2026-12-04"},
            context,
            tool_call_id="history-1",
        )
    )

    assert outcome.success is True
    assert outcome.result["invoices"] == []
    assert outcome.result["payments"] == []
    assert outcome.result["promises"] == []
    assert outcome.result["notes"] == []
    assert outcome.result["customer_tier"] == "strategic"
    assert outcome.result["sales_rep"] == "Synthetic sales representative"
    assert outcome.result["sales_rep_note"] is None
    assert outcome.result["dispute_status"] == {
        "has_disputed_invoices": False,
        "invoice_numbers": [],
    }
    assert outcome.result["overdue_history"] == []
    assert outcome.result["broken_promises"] == []
    assert all(value is False for value in outcome.result["truncated"].values())


def test_history_contract_includes_engine_overdue_and_broken_promise_fields(
    monkeypatch,
) -> None:
    context, access = _context()
    customer_id = uuid4()
    invoice_id = uuid4()
    promise_id = uuid4()
    author_id = uuid4()
    report_date = date(2026, 12, 5)
    invoice = SimpleNamespace(
        id=invoice_id,
        customer_id=customer_id,
        invoice_number="DISPUTED-1",
        invoice_date=date(2026, 11, 1),
        due_date=date(2026, 12, 3),
        amount=Decimal("100.00"),
        status="disputed",
    )
    promise = SimpleNamespace(
        id=promise_id,
        customer_id=customer_id,
        invoice_id=invoice_id,
        created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        promised_amount=Decimal("100.00"),
        promise_date=date(2026, 12, 3),
        status="pending",
        source="ui",
        recorded_by=author_id,
        resolved_at=None,
    )
    note = SimpleNamespace(
        id=uuid4(),
        note_type="sales_rep",
        text="Synthetic sales rep follow-up note.",
        author_id=author_id,
        source="ui",
        created_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(
            id=customer_id,
            tier="strategic",
            sales_rep="Synthetic sales rep",
        ),
    )
    monkeypatch.setattr(
        domain_tools,
        "derive_promise_status",
        lambda **_kwargs: ("broken", datetime(2026, 12, 4, tzinfo=timezone.utc)),
    )
    access.list = lambda model, *_args, **_kwargs: {
        domain_tools.Invoice: [invoice],
        domain_tools.Payment: [],
        domain_tools.PromiseToPay: [promise],
        domain_tools.CustomerNote: [note],
    }.get(model, [])
    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "get_customer_history",
            {"customer_id": str(customer_id), "report_date": report_date.isoformat()},
            context,
            tool_call_id="full-history-contract",
        )
    )
    assert outcome.success is True
    assert outcome.result["customer_tier"] == "strategic"
    assert outcome.result["sales_rep"] == "Synthetic sales rep"
    assert outcome.result["sales_rep_note"] == "Synthetic sales rep follow-up note."
    assert outcome.result["dispute_status"] == {
        "has_disputed_invoices": True,
        "invoice_numbers": ["DISPUTED-1"],
    }
    assert outcome.result["invoices"][0]["days_overdue"] == 2
    assert outcome.result["invoices"][0]["balance"] == "100.00"
    assert outcome.result["overdue_history"][0]["report_date"] == "2026-12-05"
    assert outcome.result["overdue_history"][0]["days_overdue"] == 2
    assert outcome.result["broken_promises"][0]["status"] == "broken"
    assert outcome.result["notes"][0]["text"] == "Synthetic sales rep follow-up note."


def test_history_output_is_bounded_and_marks_truncation(monkeypatch) -> None:
    context, access = _context()
    customer_id = uuid4()
    author_id = uuid4()
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(
            id=customer_id,
            tier="regular",
            sales_rep=None,
        ),
    )
    notes = [
        SimpleNamespace(
            id=uuid4(),
            note_type="collector",
            text=f"Synthetic note {index}",
            author_id=author_id,
            source="ui",
            created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        for index in range(domain_tools.MAX_TOOL_OUTPUT_ROWS + 1)
    ]
    access.list = lambda model, *_args, **_kwargs: {
        domain_tools.CustomerNote: notes,
    }.get(model, [])
    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "get_customer_history",
            {"customer_id": str(customer_id), "report_date": "2026-12-05"},
            context,
            tool_call_id="bounded-history",
        )
    )
    assert outcome.success is True
    assert len(outcome.result["notes"]) == domain_tools.MAX_TOOL_OUTPUT_ROWS
    assert outcome.result["truncated"]["notes"] is True


def test_portfolio_loader_ignores_payment_and_promise_for_future_invoice() -> None:
    report_date = date(2026, 12, 5)
    customer_id = uuid4()
    invoice_id = uuid4()
    future_invoice = SimpleNamespace(
        id=invoice_id,
        customer_id=customer_id,
        invoice_number="FUTURE-1",
        invoice_date=date(2026, 12, 10),
        due_date=date(2027, 1, 9),
        amount=Decimal("100.00"),
        status="open",
    )
    payment = SimpleNamespace(
        customer_id=customer_id,
        invoice_id=invoice_id,
        payment_date=date(2026, 12, 1),
        amount=Decimal("25.00"),
    )
    promise = SimpleNamespace(
        customer_id=customer_id,
        invoice_id=invoice_id,
        created_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        promised_amount=Decimal("25.00"),
        promise_date=date(2026, 12, 3),
        status="pending",
        resolved_at=None,
    )

    class Access:
        def list(self, model, *_conditions, **_kwargs):
            return {
                domain_tools.Invoice: [future_invoice],
                domain_tools.Payment: [payment],
                domain_tools.PromiseToPay: [promise],
            }.get(model, [])

    invoice_inputs, payment_inputs, promise_inputs = (
        domain_tools._load_portfolio_inputs(Access(), report_date)
    )
    assert invoice_inputs == []
    assert len(payment_inputs) == 1
    assert promise_inputs == []

    result = domain_tools.calculate_receivables(
        invoices=invoice_inputs,
        payments=payment_inputs,
        report_date=report_date,
        period_start=report_date,
        period_end=report_date,
        opening_ar=None,
    )
    assert result.total_outstanding == Decimal("0")

    access = Access()
    context = ToolContext(
        access=access,
        user=SimpleNamespace(id=uuid4(), tenant_id=uuid4(), role=Role.OWNER),
        agent_run_id=uuid4(),
    )
    registry = ToolRegistry()
    register_domain_tools(registry)
    kpis = asyncio.run(
        registry.dispatch(
            "get_portfolio_kpis",
            {"window_days": 30, "as_of": report_date.isoformat()},
            context,
            tool_call_id="future-invoice-kpis",
        )
    )
    forecast = asyncio.run(
        registry.dispatch(
            "forecast_cash",
            {"window_days": 7, "as_of": report_date.isoformat()},
            context,
            tool_call_id="future-invoice-forecast",
        )
    )
    assert kpis.success is True
    assert kpis.result["total_receivables"] == "0"
    assert forecast.success is True
    assert forecast.result["availability"] == "available"
    assert forecast.result["expected"] == "0"


def test_portfolio_loader_fails_closed_when_exact_input_exceeds_cap() -> None:
    class Access:
        def list(self, model, *_conditions, **_kwargs):
            if model is domain_tools.Invoice:
                return [SimpleNamespace()] * (domain_tools.MAX_TOOL_INPUT_ROWS + 1)
            return []

    try:
        domain_tools._load_portfolio_inputs(Access(), date(2026, 12, 5))
    except domain_tools.ToolDataLimitExceeded:
        pass
    else:
        raise AssertionError("oversized exact financial input must fail closed")


def test_risk_and_priority_engines_receive_bounded_data_access(monkeypatch) -> None:
    context, access = _context()
    customer_id = uuid4()
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(id=customer_id),
    )
    access.list = lambda model, *_args, **_kwargs: (
        [SimpleNamespace()] * (domain_tools.MAX_TOOL_INPUT_ROWS + 1)
        if model is domain_tools.Invoice
        else []
    )

    def risk_loader(bounded_access, *_args):
        bounded_access.list(domain_tools.Invoice)

    def priority_loader(bounded_access, *_args):
        bounded_access.list(domain_tools.Invoice)

    monkeypatch.setattr(domain_tools, "calculate_customer_risk", risk_loader)
    monkeypatch.setattr(domain_tools, "calculate_collection_queue", priority_loader)
    registry = ToolRegistry()
    register_domain_tools(registry)
    for name in ("calculate_risk", "calculate_priority"):
        outcome = asyncio.run(
            registry.dispatch(
                name,
                {"customer_id": str(customer_id), "report_date": "2026-12-05"},
                context,
                tool_call_id=f"bounded-input-{name}",
            )
        )
        assert outcome.success is False
        assert outcome.rejected_reason == REJECT_HANDLER_ERROR
        assert outcome.result is None


def test_customer_receivables_ignores_payment_on_future_invoice(monkeypatch) -> None:
    context, access = _context()
    customer_id = uuid4()
    invoice_id = uuid4()
    future_invoice = SimpleNamespace(
        id=invoice_id,
        customer_id=customer_id,
        invoice_number="FUTURE-1",
        invoice_date=date(2026, 12, 10),
        due_date=date(2027, 1, 9),
        amount=Decimal("100.00"),
        status="open",
    )
    payment = SimpleNamespace(
        customer_id=customer_id,
        invoice_id=invoice_id,
        payment_date=date(2026, 12, 1),
        amount=Decimal("25.00"),
    )
    monkeypatch.setattr(
        domain_tools,
        "get_accessible_customer",
        lambda *_args: SimpleNamespace(id=customer_id),
    )
    access.list = lambda model, *_args, **_kwargs: {
        domain_tools.Invoice: [future_invoice],
        domain_tools.Payment: [payment],
    }.get(model, [])
    registry = ToolRegistry()
    register_domain_tools(registry)
    outcome = asyncio.run(
        registry.dispatch(
            "get_receivables",
            {"customer_id": str(customer_id), "report_date": "2026-12-05"},
            context,
            tool_call_id="customer-future-payment",
        )
    )
    assert outcome.success is True
    assert outcome.result["total_outstanding"] == "0"
