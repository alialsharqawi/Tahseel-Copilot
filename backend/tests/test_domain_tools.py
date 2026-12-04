from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import services.domain_tools as domain_tools
from auth.permissions import Role
from services.domain_tools import register_domain_tools
from services.tool_registry import ToolContext, ToolRegistry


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
            forecasted_invoice_keys=(("CUS", "INV"),),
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
        lambda *_args: SimpleNamespace(id=customer_id),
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
