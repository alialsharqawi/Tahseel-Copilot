from __future__ import annotations

import os
import re
import subprocess
import sys
import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    UniqueConstraint,
    inspect,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PostgreSQLUUID
from sqlalchemy.orm import configure_mappers
from pgvector.sqlalchemy import VECTOR

from alembic import command
from alembic.config import Config
from db.models import Base

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_CONFIG = BACKEND_DIR / "alembic.ini"

EXPECTED_COLUMNS = {
    "tenants": {"id", "name", "industry", "created_at"},
    "users": {
        "id",
        "tenant_id",
        "name",
        "email",
        "password_hash",
        "role",
        "created_at",
    },
    "customers": {
        "id",
        "tenant_id",
        "name",
        "phone",
        "email",
        "credit_limit",
        "payment_terms",
        "tier",
        "sales_rep",
        "assigned_collector",
        "preferred_channel",
        "contact_person",
        "status",
        "created_at",
    },
    "invoices": {
        "id",
        "tenant_id",
        "customer_id",
        "invoice_number",
        "invoice_date",
        "due_date",
        "amount",
        "paid_amount",
        "status",
        "dispute_reason",
        "disputed_by",
        "disputed_at",
        "created_at",
    },
    "payments": {
        "id",
        "tenant_id",
        "customer_id",
        "invoice_id",
        "amount",
        "payment_date",
        "method",
        "created_at",
    },
    "promises_to_pay": {
        "id",
        "tenant_id",
        "customer_id",
        "invoice_id",
        "promised_amount",
        "promise_date",
        "status",
        "source",
        "recorded_by",
        "created_at",
        "resolved_at",
        "deleted_at",
    },
    "customer_notes": {
        "id",
        "tenant_id",
        "customer_id",
        "note_type",
        "text",
        "embedding",
        "author_id",
        "source",
        "created_at",
        "deleted_at",
    },
    "recommendations": {
        "id",
        "tenant_id",
        "customer_id",
        "agent_run_id",
        "action",
        "reasons",
        "citations",
        "requires_manager_review",
        "status",
        "decided_by",
        "decided_at",
        "decision_reason",
        "created_at",
    },
    "draft_versions": {
        "id",
        "tenant_id",
        "recommendation_id",
        "tone",
        "original_text",
        "edited_text",
        "edit_reason",
        "check_result",
        "created_by",
        "created_at",
    },
    "collection_tasks": {
        "id",
        "tenant_id",
        "customer_id",
        "recommendation_id",
        "assigned_to",
        "priority",
        "action",
        "due_at",
        "status",
        "notes",
        "created_by",
        "created_at",
    },
    "conversations": {
        "id",
        "tenant_id",
        "user_id",
        "customer_id",
        "created_at",
    },
    "messages": {
        "id",
        "tenant_id",
        "conversation_id",
        "role",
        "content",
        "tool_calls",
        "is_summary",
        "created_at",
    },
    "documents": {
        "id",
        "tenant_id",
        "name",
        "type",
        "storage_path",
        "uploaded_by",
        "effective_date",
        "created_at",
    },
    "document_chunks": {
        "id",
        "tenant_id",
        "document_id",
        "customer_id",
        "policy_type",
        "section",
        "page",
        "effective_date",
        "text",
        "embedding",
        "created_at",
    },
    "tenant_settings": {"tenant_id", "settings", "updated_by", "updated_at"},
    "policy_rules": {
        "id",
        "tenant_id",
        "name",
        "rule_type",
        "condition",
        "outcome",
        "source_document_id",
        "source_section",
        "confirmed_by",
        "confirmed_at",
        "active",
    },
    "risk_scores": {
        "id",
        "tenant_id",
        "customer_id",
        "score",
        "level",
        "factors",
        "calculated_at",
    },
    "agent_runs": {
        "id",
        "tenant_id",
        "user_id",
        "run_type",
        "input",
        "output",
        "tools_used",
        "status",
        "model",
        "prompt_tokens",
        "completion_tokens",
        "cost_estimate",
        "latency_ms",
        "created_at",
    },
    "audit_logs": {
        "id",
        "tenant_id",
        "user_id",
        "action",
        "entity_type",
        "entity_id",
        "before",
        "after",
        "created_at",
    },
}

EXPECTED_FOREIGN_KEYS = {
    "users": {"tenant_id": ("tenants", "id", False)},
    "customers": {
        "tenant_id": ("tenants", "id", False),
        "assigned_collector": ("users", "id", True),
    },
    "invoices": {
        "tenant_id": ("tenants", "id", False),
        "customer_id": ("customers", "id", False),
        "disputed_by": ("users", "id", True),
    },
    "payments": {
        "tenant_id": ("tenants", "id", False),
        "customer_id": ("customers", "id", False),
        "invoice_id": ("invoices", "id", False),
    },
    "promises_to_pay": {
        "tenant_id": ("tenants", "id", False),
        "customer_id": ("customers", "id", False),
        "invoice_id": ("invoices", "id", False),
        "recorded_by": ("users", "id", False),
    },
    "customer_notes": {
        "tenant_id": ("tenants", "id", False),
        "customer_id": ("customers", "id", False),
        "author_id": ("users", "id", False),
    },
    "recommendations": {
        "tenant_id": ("tenants", "id", False),
        "customer_id": ("customers", "id", False),
        "agent_run_id": ("agent_runs", "id", False),
        "decided_by": ("users", "id", True),
    },
    "draft_versions": {
        "tenant_id": ("tenants", "id", False),
        "recommendation_id": ("recommendations", "id", False),
        "created_by": ("users", "id", False),
    },
    "collection_tasks": {
        "tenant_id": ("tenants", "id", False),
        "customer_id": ("customers", "id", False),
        "recommendation_id": ("recommendations", "id", False),
        "assigned_to": ("users", "id", False),
        "created_by": ("users", "id", False),
    },
    "conversations": {
        "tenant_id": ("tenants", "id", False),
        "user_id": ("users", "id", False),
        "customer_id": ("customers", "id", True),
    },
    "messages": {
        "tenant_id": ("tenants", "id", False),
        "conversation_id": ("conversations", "id", False),
    },
    "documents": {
        "tenant_id": ("tenants", "id", False),
        "uploaded_by": ("users", "id", False),
    },
    "document_chunks": {
        "tenant_id": ("tenants", "id", False),
        "document_id": ("documents", "id", False),
        "customer_id": ("customers", "id", True),
    },
    "tenant_settings": {
        "tenant_id": ("tenants", "id", False),
        "updated_by": ("users", "id", True),
    },
    "policy_rules": {
        "tenant_id": ("tenants", "id", False),
        "source_document_id": ("documents", "id", False),
        "confirmed_by": ("users", "id", True),
    },
    "risk_scores": {
        "tenant_id": ("tenants", "id", False),
        "customer_id": ("customers", "id", False),
    },
    "agent_runs": {
        "tenant_id": ("tenants", "id", False),
        "user_id": ("users", "id", False),
    },
    "audit_logs": {
        "tenant_id": ("tenants", "id", False),
        "user_id": ("users", "id", False),
    },
}

EXPECTED_TENANT_FOREIGN_KEYS = {
    "fk_customers_tenant_assigned_collector_users": (
        "customers",
        ("tenant_id", "assigned_collector"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_invoices_tenant_customer_customers": (
        "invoices",
        ("tenant_id", "customer_id"),
        "customers",
        ("tenant_id", "id"),
    ),
    "fk_invoices_tenant_disputed_by_users": (
        "invoices",
        ("tenant_id", "disputed_by"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_payments_tenant_customer_customers": (
        "payments",
        ("tenant_id", "customer_id"),
        "customers",
        ("tenant_id", "id"),
    ),
    "fk_payments_tenant_invoice_invoices": (
        "payments",
        ("tenant_id", "invoice_id"),
        "invoices",
        ("tenant_id", "id"),
    ),
    "fk_payments_tenant_customer_invoice_invoices": (
        "payments",
        ("tenant_id", "customer_id", "invoice_id"),
        "invoices",
        ("tenant_id", "customer_id", "id"),
    ),
    "fk_promises_to_pay_tenant_customer_customers": (
        "promises_to_pay",
        ("tenant_id", "customer_id"),
        "customers",
        ("tenant_id", "id"),
    ),
    "fk_promises_to_pay_tenant_invoice_invoices": (
        "promises_to_pay",
        ("tenant_id", "invoice_id"),
        "invoices",
        ("tenant_id", "id"),
    ),
    "fk_promises_to_pay_tenant_customer_invoice_invoices": (
        "promises_to_pay",
        ("tenant_id", "customer_id", "invoice_id"),
        "invoices",
        ("tenant_id", "customer_id", "id"),
    ),
    "fk_promises_to_pay_tenant_recorded_by_users": (
        "promises_to_pay",
        ("tenant_id", "recorded_by"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_customer_notes_tenant_customer_customers": (
        "customer_notes",
        ("tenant_id", "customer_id"),
        "customers",
        ("tenant_id", "id"),
    ),
    "fk_customer_notes_tenant_author_users": (
        "customer_notes",
        ("tenant_id", "author_id"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_agent_runs_tenant_user_users": (
        "agent_runs",
        ("tenant_id", "user_id"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_recommendations_tenant_customer_customers": (
        "recommendations",
        ("tenant_id", "customer_id"),
        "customers",
        ("tenant_id", "id"),
    ),
    "fk_recommendations_tenant_agent_run_agent_runs": (
        "recommendations",
        ("tenant_id", "agent_run_id"),
        "agent_runs",
        ("tenant_id", "id"),
    ),
    "fk_recommendations_tenant_decided_by_users": (
        "recommendations",
        ("tenant_id", "decided_by"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_draft_versions_tenant_recommendation_recommendations": (
        "draft_versions",
        ("tenant_id", "recommendation_id"),
        "recommendations",
        ("tenant_id", "id"),
    ),
    "fk_draft_versions_tenant_created_by_users": (
        "draft_versions",
        ("tenant_id", "created_by"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_collection_tasks_tenant_customer_customers": (
        "collection_tasks",
        ("tenant_id", "customer_id"),
        "customers",
        ("tenant_id", "id"),
    ),
    "fk_collection_tasks_tenant_recommendation_recommendations": (
        "collection_tasks",
        ("tenant_id", "recommendation_id"),
        "recommendations",
        ("tenant_id", "id"),
    ),
    "fk_collection_tasks_tenant_assigned_to_users": (
        "collection_tasks",
        ("tenant_id", "assigned_to"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_collection_tasks_tenant_created_by_users": (
        "collection_tasks",
        ("tenant_id", "created_by"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_conversations_tenant_user_users": (
        "conversations",
        ("tenant_id", "user_id"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_conversations_tenant_customer_customers": (
        "conversations",
        ("tenant_id", "customer_id"),
        "customers",
        ("tenant_id", "id"),
    ),
    "fk_messages_tenant_conversation_conversations": (
        "messages",
        ("tenant_id", "conversation_id"),
        "conversations",
        ("tenant_id", "id"),
    ),
    "fk_documents_tenant_uploaded_by_users": (
        "documents",
        ("tenant_id", "uploaded_by"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_document_chunks_tenant_document_documents": (
        "document_chunks",
        ("tenant_id", "document_id"),
        "documents",
        ("tenant_id", "id"),
    ),
    "fk_document_chunks_tenant_customer_customers": (
        "document_chunks",
        ("tenant_id", "customer_id"),
        "customers",
        ("tenant_id", "id"),
    ),
    "fk_tenant_settings_tenant_updated_by_users": (
        "tenant_settings",
        ("tenant_id", "updated_by"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_policy_rules_tenant_source_document_documents": (
        "policy_rules",
        ("tenant_id", "source_document_id"),
        "documents",
        ("tenant_id", "id"),
    ),
    "fk_policy_rules_tenant_confirmed_by_users": (
        "policy_rules",
        ("tenant_id", "confirmed_by"),
        "users",
        ("tenant_id", "id"),
    ),
    "fk_risk_scores_tenant_customer_customers": (
        "risk_scores",
        ("tenant_id", "customer_id"),
        "customers",
        ("tenant_id", "id"),
    ),
    "fk_audit_logs_tenant_user_users": (
        "audit_logs",
        ("tenant_id", "user_id"),
        "users",
        ("tenant_id", "id"),
    ),
}

EXPECTED_ENUMS = {
    "users": {"role": ("OWNER", "FINANCE_MANAGER", "COLLECTOR")},
    "customers": {
        "tier": ("strategic", "regular"),
        "preferred_channel": ("call", "whatsapp", "email"),
        "status": ("active", "inactive"),
    },
    "invoices": {"status": ("open", "paid", "disputed")},
    "promises_to_pay": {
        "status": ("pending", "kept", "broken"),
        "source": ("ui", "import"),
    },
    "customer_notes": {
        "note_type": ("collector", "sales_rep", "call_outcome"),
        "source": ("ui", "import"),
    },
    "recommendations": {
        "action": (
            "CALL",
            "WHATSAPP",
            "EMAIL",
            "WAIT",
            "ESCALATE_TO_MANAGER",
            "TALK_TO_SALES_REP",
        ),
        "status": ("pending", "approved", "edited", "rejected"),
    },
    "draft_versions": {"tone": ("formal", "friendly", "firm")},
    "collection_tasks": {
        "priority": ("HIGH", "MEDIUM", "LOW"),
        "action": (
            "CALL",
            "WHATSAPP",
            "EMAIL",
            "WAIT",
            "ESCALATE_TO_MANAGER",
            "TALK_TO_SALES_REP",
        ),
        "status": ("pending", "done", "cancelled"),
    },
    "messages": {"role": ("user", "assistant", "tool")},
    "documents": {
        "type": (
            "credit_policy",
            "collection_policy",
            "payment_terms",
            "template",
            "contract",
            "other",
        )
    },
    "policy_rules": {
        "rule_type": ("escalation", "grace_period", "limit", "review_required")
    },
    "risk_scores": {"level": ("LOW", "MEDIUM", "HIGH", "CRITICAL")},
}

EXPECTED_VALUE_CHECKS = {
    "invoices": {
        "ck_invoices_amount_positive": "amount > 0",
        "ck_invoices_paid_amount_non_negative": "paid_amount >= 0",
        "ck_invoices_due_date_on_or_after_invoice_date": "due_date >= invoice_date",
    },
    "payments": {
        "ck_payments_amount_positive": "amount > 0",
    },
    "promises_to_pay": {
        "ck_promises_to_pay_promised_amount_positive": "promised_amount > 0",
    },
    "risk_scores": {
        "ck_risk_scores_score_range": "score >= 0 AND score <= 100",
    },
}

EXPECTED_INDEXES = {
    "users": {"uq_users_tenant_lower_email": ("tenant_id", "email")},
    "customers": {
        "ix_customers_tenant_assigned_collector": ("tenant_id", "assigned_collector")
    },
    "invoices": {
        "ix_invoices_tenant_customer_due": ("tenant_id", "customer_id", "due_date")
    },
    "payments": {
        "ix_payments_tenant_invoice": ("tenant_id", "invoice_id"),
        "ix_payments_tenant_customer_date": (
            "tenant_id",
            "customer_id",
            "payment_date",
        ),
    },
    "promises_to_pay": {
        "ix_promises_to_pay_tenant_customer_deleted": (
            "tenant_id",
            "customer_id",
            "deleted_at",
        ),
        "uq_promises_to_pay_tenant_invoice_active": (
            "tenant_id",
            "invoice_id",
        ),
    },
    "risk_scores": {
        "ix_risk_scores_tenant_customer_calculated": (
            "tenant_id",
            "customer_id",
            "calculated_at",
        )
    },
    "customer_notes": {
        "ix_customer_notes_tenant_id": ("tenant_id",),
        "ix_customer_notes_tenant_customer_deleted_created": (
            "tenant_id",
            "customer_id",
            "deleted_at",
            "created_at",
        ),
    },
    "agent_runs": {"ix_agent_runs_tenant_created": ("tenant_id", "created_at")},
    "recommendations": {
        "ix_recommendations_tenant_customer_created": (
            "tenant_id",
            "customer_id",
            "created_at",
        )
    },
    "draft_versions": {
        "ix_draft_versions_tenant_recommendation_created": (
            "tenant_id",
            "recommendation_id",
            "created_at",
        )
    },
    "document_chunks": {
        "ix_document_chunks_tenant_id": ("tenant_id",),
        "ix_document_chunks_tenant_document": ("tenant_id", "document_id"),
    },
    "policy_rules": {"ix_policy_rules_tenant_active": ("tenant_id", "active")},
    "conversations": {
        "ix_conversations_tenant_user_customer_created": (
            "tenant_id",
            "user_id",
            "customer_id",
            "created_at",
        )
    },
    "messages": {
        "ix_messages_tenant_conversation_created": (
            "tenant_id",
            "conversation_id",
            "created_at",
        )
    },
    "collection_tasks": {
        "uq_collection_tasks_tenant_recommendation_pending": (
            "tenant_id",
            "recommendation_id",
        ),
        "ix_collection_tasks_tenant_created": ("tenant_id", "created_at"),
        "ix_collection_tasks_tenant_assigned_created": (
            "tenant_id",
            "assigned_to",
            "created_at",
        ),
    },
    "audit_logs": {"ix_audit_logs_tenant_created": ("tenant_id", "created_at")},
}

EXPECTED_NULLABLE_COLUMNS = {
    "customers": {
        "phone",
        "email",
        "credit_limit",
        "sales_rep",
        "assigned_collector",
        "preferred_channel",
        "contact_person",
    },
    "invoices": {"dispute_reason", "disputed_by", "disputed_at"},
    "promises_to_pay": {"resolved_at", "deleted_at", "source"},
    "customer_notes": {"embedding", "deleted_at"},
    "agent_runs": {
        "output",
        "model",
        "prompt_tokens",
        "completion_tokens",
        "cost_estimate",
        "latency_ms",
    },
    "recommendations": {"decided_by", "decided_at", "decision_reason"},
    "draft_versions": {"edited_text", "edit_reason"},
    "collection_tasks": {"notes"},
    "conversations": {"customer_id"},
    "messages": {"tool_calls"},
    "documents": {"effective_date"},
    "document_chunks": {
        "customer_id",
        "section",
        "page",
        "effective_date",
        "embedding",
    },
    "tenant_settings": {"updated_by"},
    "policy_rules": {"confirmed_by", "confirmed_at"},
    "audit_logs": {"before", "after"},
}

UUID_COLUMNS = {
    "id",
    "tenant_id",
    "assigned_collector",
    "customer_id",
    "disputed_by",
    "invoice_id",
    "recorded_by",
    "author_id",
    "agent_run_id",
    "decided_by",
    "recommendation_id",
    "created_by",
    "assigned_to",
    "user_id",
    "conversation_id",
    "uploaded_by",
    "document_id",
    "source_document_id",
    "confirmed_by",
    "updated_by",
}

DATE_COLUMNS = {
    ("invoices", "invoice_date"),
    ("invoices", "due_date"),
    ("payments", "payment_date"),
    ("promises_to_pay", "promise_date"),
    ("documents", "effective_date"),
    ("document_chunks", "effective_date"),
}

DATETIME_COLUMNS = {
    (table, column)
    for table, columns in {
        "tenants": ("created_at",),
        "users": ("created_at",),
        "customers": ("created_at",),
        "invoices": ("disputed_at", "created_at"),
        "payments": ("created_at",),
        "promises_to_pay": ("created_at", "resolved_at", "deleted_at"),
        "customer_notes": ("created_at", "deleted_at"),
        "recommendations": ("decided_at", "created_at"),
        "draft_versions": ("created_at",),
        "collection_tasks": ("due_at", "created_at"),
        "conversations": ("created_at",),
        "messages": ("created_at",),
        "documents": ("created_at",),
        "document_chunks": ("created_at",),
        "tenant_settings": ("updated_at",),
        "policy_rules": ("confirmed_at",),
        "risk_scores": ("calculated_at",),
        "agent_runs": ("created_at",),
        "audit_logs": ("created_at",),
    }.items()
    for column in columns
}

JSONB_COLUMNS = {
    ("audit_logs", "before"),
    ("audit_logs", "after"),
    ("agent_runs", "input"),
    ("agent_runs", "output"),
    ("agent_runs", "tools_used"),
    ("recommendations", "reasons"),
    ("recommendations", "citations"),
    ("draft_versions", "check_result"),
    ("messages", "tool_calls"),
    ("tenant_settings", "settings"),
    ("policy_rules", "condition"),
    ("policy_rules", "outcome"),
    ("risk_scores", "factors"),
}


def test_all_documented_tables_and_columns_are_present() -> None:
    assert set(Base.metadata.tables) == set(EXPECTED_COLUMNS)
    assert len(Base.metadata.tables) == 19

    for table_name, expected_columns in EXPECTED_COLUMNS.items():
        assert set(Base.metadata.tables[table_name].columns.keys()) == expected_columns

    for table_name in EXPECTED_COLUMNS.keys() - {"tenants"}:
        assert "tenant_id" in Base.metadata.tables[table_name].columns


def test_primary_and_foreign_keys_match_the_dictionary() -> None:
    for table_name, table in Base.metadata.tables.items():
        expected_primary_key = (
            {"tenant_id"} if table_name == "tenant_settings" else {"id"}
        )
        assert {
            column.name for column in table.primary_key.columns
        } == expected_primary_key
        assert all(not column.nullable for column in table.primary_key.columns)

        actual_foreign_keys = {
            (
                column.name,
                foreign_key.column.table.name,
                foreign_key.column.name,
                column.nullable,
            )
            for column in table.columns
            for foreign_key in column.foreign_keys
        }
        expected_foreign_keys = {
            (column_name, target_table, target_column, nullable)
            for column_name, (target_table, target_column, nullable) in (
                EXPECTED_FOREIGN_KEYS.get(table_name, {}).items()
            )
        }
        assert expected_foreign_keys <= actual_foreign_keys

    actual_tenant_foreign_keys = {
        constraint.name: (
            table.name,
            tuple(element.parent.name for element in constraint.elements),
            constraint.elements[0].column.table.name,
            tuple(element.column.name for element in constraint.elements),
        )
        for table in Base.metadata.tables.values()
        for constraint in table.constraints
        if isinstance(constraint, ForeignKeyConstraint)
        and constraint.name in EXPECTED_TENANT_FOREIGN_KEYS
    }
    assert actual_tenant_foreign_keys == EXPECTED_TENANT_FOREIGN_KEYS


def test_nullability_and_server_defaults_are_explicit() -> None:
    timestamp_defaults = {
        "tenants": {"created_at"},
        "users": {"created_at"},
        "customers": {"created_at"},
        "invoices": {"created_at"},
        "payments": {"created_at"},
        "promises_to_pay": {"created_at"},
        "customer_notes": {"created_at"},
        "recommendations": {"created_at"},
        "draft_versions": {"created_at"},
        "collection_tasks": {"created_at"},
        "conversations": {"created_at"},
        "messages": {"created_at"},
        "documents": {"created_at"},
        "document_chunks": {"created_at"},
        "tenant_settings": {"updated_at"},
        "policy_rules": set(),
        "risk_scores": {"calculated_at"},
        "agent_runs": {"created_at"},
        "audit_logs": {"created_at"},
    }

    for table_name, table in Base.metadata.tables.items():
        expected_nullable = EXPECTED_NULLABLE_COLUMNS.get(table_name, set())
        expected_server_defaults = timestamp_defaults[table_name]
        for column in table.columns:
            assert column.nullable == (column.name in expected_nullable), (
                table_name,
                column.name,
            )
            has_expected_default = column.name in expected_server_defaults or (
                column.name == "id" and table_name != "tenant_settings"
            )
            assert (column.server_default is not None) == has_expected_default, (
                table_name,
                column.name,
            )


def test_documented_types_are_used() -> None:
    all_columns = {
        (table_name, column.name): column
        for table_name, table in Base.metadata.tables.items()
        for column in table.columns
    }

    for (table_name, column_name), column in all_columns.items():
        if column_name in UUID_COLUMNS:
            assert isinstance(column.type, PostgreSQLUUID), (table_name, column_name)
        elif (table_name, column_name) in DATE_COLUMNS:
            assert isinstance(column.type, Date), (table_name, column_name)
        elif (table_name, column_name) in DATETIME_COLUMNS:
            assert isinstance(column.type, DateTime), (table_name, column_name)
            assert column.type.timezone, (table_name, column_name)
        elif (table_name, column_name) in JSONB_COLUMNS:
            assert isinstance(column.type, JSONB), (table_name, column_name)
        elif (table_name, column_name) in {
            ("customers", "credit_limit"),
            ("invoices", "amount"),
            ("invoices", "paid_amount"),
            ("payments", "amount"),
            ("promises_to_pay", "promised_amount"),
            ("agent_runs", "cost_estimate"),
        }:
            assert isinstance(column.type, Numeric), (table_name, column_name)
            expected_precision = 12 if column_name == "cost_estimate" else 14
            expected_scale = 8 if column_name == "cost_estimate" else 2
            assert (column.type.precision, column.type.scale) == (
                expected_precision,
                expected_scale,
            )
        elif (table_name, column_name) == ("risk_scores", "score"):
            assert isinstance(column.type, SmallInteger)
        elif (table_name, column_name) in {
            ("document_chunks", "page"),
            ("agent_runs", "prompt_tokens"),
            ("agent_runs", "completion_tokens"),
            ("agent_runs", "latency_ms"),
        }:
            assert isinstance(column.type, Integer), (table_name, column_name)
        elif (table_name, column_name) in {
            ("recommendations", "requires_manager_review"),
            ("messages", "is_summary"),
            ("policy_rules", "active"),
        }:
            assert isinstance(column.type, Boolean), (table_name, column_name)
        elif (table_name, column_name) in {
            ("customer_notes", "embedding"),
            ("document_chunks", "embedding"),
        }:
            assert isinstance(column.type, VECTOR), (table_name, column_name)
            assert column.type.dim is None
        else:
            assert isinstance(column.type, Text), (table_name, column_name)


def test_documented_enum_checks_indexes_and_unique_constraint() -> None:
    all_checked_tables = set(EXPECTED_ENUMS) | set(EXPECTED_VALUE_CHECKS)
    for table_name in all_checked_tables:
        checks = {
            constraint.name: constraint
            for constraint in Base.metadata.tables[table_name].constraints
            if isinstance(constraint, CheckConstraint)
        }
        expected_enums = EXPECTED_ENUMS.get(table_name, {})
        expected_values = EXPECTED_VALUE_CHECKS.get(table_name, {})
        assert len(checks) == len(expected_enums) + len(expected_values)
        for column_name, values in expected_enums.items():
            check = checks[f"ck_{table_name}_{column_name}_allowed_values"]
            allowed_values = ", ".join(f"'{value}'" for value in values)
            assert check.sqltext.text == f"{column_name} IN ({allowed_values})"
        for constraint_name, expression in expected_values.items():
            assert checks[constraint_name].sqltext.text == expression

    for table_name, expected_indexes in EXPECTED_INDEXES.items():
        actual_indexes = {
            index.name: tuple(column.name for column in index.columns)
            for index in Base.metadata.tables[table_name].indexes
        }
        assert actual_indexes == expected_indexes

    promise_indexes = {
        index.name: index for index in Base.metadata.tables["promises_to_pay"].indexes
    }
    active_invoice_index = promise_indexes["uq_promises_to_pay_tenant_invoice_active"]
    assert active_invoice_index.unique
    postgresql_options = active_invoice_index.dialect_options["postgresql"]
    assert (
        str(postgresql_options["where"]) == "deleted_at IS NULL AND status = 'pending'"
    )

    task_indexes = {
        index.name: index for index in Base.metadata.tables["collection_tasks"].indexes
    }
    pending_task_index = task_indexes[
        "uq_collection_tasks_tenant_recommendation_pending"
    ]
    assert pending_task_index.unique
    task_postgresql_options = pending_task_index.dialect_options["postgresql"]
    assert str(task_postgresql_options["where"]) == "status = 'pending'"

    invoice_unique_constraints = {
        constraint.name: tuple(column.name for column in constraint.columns)
        for constraint in Base.metadata.tables["invoices"].constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert invoice_unique_constraints == {
        "uq_invoices_tenant_invoice_number": ("tenant_id", "invoice_number"),
        "uq_invoices_tenant_id": ("tenant_id", "id"),
        "uq_invoices_tenant_customer_id": ("tenant_id", "customer_id", "id"),
    }
    for table_name, constraint_name in (
        ("users", "uq_users_tenant_id"),
        ("customers", "uq_customers_tenant_id"),
        ("agent_runs", "uq_agent_runs_tenant_id"),
        ("recommendations", "uq_recommendations_tenant_id"),
        ("conversations", "uq_conversations_tenant_id"),
        ("documents", "uq_documents_tenant_id"),
    ):
        constraints = {
            constraint.name: tuple(column.name for column in constraint.columns)
            for constraint in Base.metadata.tables[table_name].constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert constraints[constraint_name] == ("tenant_id", "id")


def test_all_foreign_keys_have_orm_relationships() -> None:
    configure_mappers()

    for table_name, table in Base.metadata.tables.items():
        model = next(
            mapper.class_
            for mapper in Base.registry.mappers
            if mapper.local_table is table
        )
        relationship_columns = {
            column
            for relationship_property in inspect(model).relationships
            for column in relationship_property.local_columns
        }
        foreign_key_columns = {foreign_key.parent for foreign_key in table.foreign_keys}
        assert foreign_key_columns <= relationship_columns


def test_initial_migration_renders_all_tables_and_unbounded_vectors() -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = (
        "postgresql+psycopg://postgres:postgres@localhost:5432/tahseel"
    )
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    for table_name in EXPECTED_COLUMNS:
        assert re.search(rf"CREATE TABLE {table_name}\s*\(", result.stdout)
    assert result.stdout.count("CREATE TABLE ") == 20
    assert result.stdout.count("VECTOR") == 2
    assert "VECTOR(" not in result.stdout
    assert "USING hnsw" not in result.stdout.lower()
    assert "USING ivfflat" not in result.stdout.lower()
    for table_name, expected_constraints in EXPECTED_ENUMS.items():
        for column_name in expected_constraints:
            constraint_name = f"ck_{table_name}_{column_name}_allowed_values"
            assert f"CONSTRAINT {constraint_name}" in result.stdout
    for expected_values in EXPECTED_VALUE_CHECKS.values():
        for constraint_name in expected_values:
            assert f"CONSTRAINT {constraint_name}" in result.stdout
    for constraint_name in EXPECTED_TENANT_FOREIGN_KEYS:
        assert f"CONSTRAINT {constraint_name}" in result.stdout
    for constraint_name in (
        "uq_users_tenant_id",
        "uq_customers_tenant_id",
        "uq_invoices_tenant_id",
        "uq_invoices_tenant_customer_id",
        "uq_agent_runs_tenant_id",
        "uq_recommendations_tenant_id",
        "uq_conversations_tenant_id",
        "uq_documents_tenant_id",
    ):
        assert f"CONSTRAINT {constraint_name}" in result.stdout
    for indexes in EXPECTED_INDEXES.values():
        for index_name in indexes:
            assert (
                f"CREATE INDEX {index_name}" in result.stdout
                or f"CREATE UNIQUE INDEX {index_name}" in result.stdout
            )
    assert (
        "CREATE UNIQUE INDEX uq_users_tenant_lower_email ON users (tenant_id, lower(email))"
        in result.stdout
    )
    assert (
        "CREATE UNIQUE INDEX uq_documents_tenant_name_type_effective_date "
        "ON documents (tenant_id, name, type, effective_date)" in result.stdout
    )
    assert (
        "CREATE UNIQUE INDEX uq_documents_tenant_name_type_null_effective_date "
        "ON documents (tenant_id, name, type)" in result.stdout
    )
    users_unique_index = next(
        idx
        for idx in Base.metadata.tables["users"].indexes
        if idx.name == "uq_users_tenant_lower_email"
    )
    assert users_unique_index.unique is True
    assert "CONSTRAINT uq_invoices_tenant_invoice_number" in result.stdout

    downgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "downgrade",
            "0004_document_duplicate_guard:0003_unique_tenant_user_email",
            "--sql",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert downgrade.returncode == 0, downgrade.stderr
    assert "DROP INDEX uq_documents_tenant_name_type_effective_date" in downgrade.stdout
    assert (
        "DROP INDEX uq_documents_tenant_name_type_null_effective_date"
        in downgrade.stdout
    )


def test_promise_source_migration_preserves_legacy_rows_as_null() -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = (
        "postgresql+psycopg://postgres:postgres@localhost:5432/tahseel"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0006_customer_memory_soft_delete:head",
            "--sql",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    sql = result.stdout.lower()
    assert "alter table promises_to_pay add column source text" in sql
    assert (
        "add constraint ck_promises_to_pay_source_allowed_values "
        "check (source in ('ui', 'import'))"
    ) in sql
    assert "update promises_to_pay" not in sql

    downgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "downgrade",
            "head:0006_customer_memory_soft_delete",
            "--sql",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert downgrade.returncode == 0, downgrade.stderr
    assert (
        "DROP CONSTRAINT ck_promises_to_pay_source_allowed_values" in downgrade.stdout
    )


def test_audit_append_only_migration_sql_omits_password_and_drop_owned_by() -> None:
    secret_password = "offline-sql-sentinel-app-password-should-not-leak"
    environment = os.environ.copy()
    environment["DATABASE_URL"] = (
        "postgresql+psycopg://postgres:postgres@localhost:5432/tahseel"
    )
    environment["TAHSEEL_APP_DB_PASSWORD"] = secret_password

    upgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0008_promise_pending_unique:0009_audit_append_only",
            "--sql",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert upgrade.returncode == 0, upgrade.stderr
    assert secret_password not in upgrade.stdout
    assert (
        "CREATE UNIQUE INDEX uq_collection_tasks_tenant_recommendation_pending"
        in upgrade.stdout
    )
    assert "REVOKE ALL PRIVILEGES ON audit_logs FROM tahseel_app" in upgrade.stdout
    assert "GRANT SELECT, INSERT ON audit_logs TO tahseel_app" in upgrade.stdout
    assert "REVOKE ALL PRIVILEGES ON alembic_version FROM tahseel_app" in upgrade.stdout

    downgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "downgrade",
            "0009_audit_append_only:0008_promise_pending_unique",
            "--sql",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert downgrade.returncode == 0, downgrade.stderr
    assert secret_password not in downgrade.stdout
    assert "DROP OWNED BY" not in downgrade.stdout.upper()
    assert (
        "DROP INDEX uq_collection_tasks_tenant_recommendation_pending"
        in downgrade.stdout
    )


def test_customer_memory_migration_refuses_existing_active_duplicates() -> None:
    migration_path = (
        BACKEND_DIR / "alembic" / "versions" / "0006_customer_memory_soft_delete.py"
    )
    spec = importlib.util.spec_from_file_location(
        "customer_memory_soft_delete_migration",
        migration_path,
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    connection = Mock()
    connection.execute.return_value.first.return_value = ("tenant", "invoice")
    with pytest.raises(RuntimeError, match="duplicate records require manual review"):
        migration._assert_no_active_duplicate_promises(connection)

    query = str(connection.execute.call_args.args[0]).lower()
    assert "where deleted_at is null" in query
    assert "group by tenant_id, invoice_id" in query
    assert "having count(*) > 1" in query

    connection.execute.return_value.first.return_value = None
    migration._assert_no_active_duplicate_promises(connection)


def test_migration_0010_upgrade_and_downgrade_sql() -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = (
        "postgresql+psycopg://postgres:postgres@localhost:5432/tahseel"
    )
    upgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "upgrade",
            "0009_audit_append_only:0010_integrity_checks_indexes",
            "--sql",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert upgrade.returncode == 0, upgrade.stderr
    assert "CONSTRAINT uq_invoices_tenant_customer_id UNIQUE" in upgrade.stdout
    assert "CONSTRAINT fk_payments_tenant_customer_invoice_invoices" in upgrade.stdout
    assert (
        "CONSTRAINT fk_promises_to_pay_tenant_customer_invoice_invoices"
        in upgrade.stdout
    )
    for expected_values in EXPECTED_VALUE_CHECKS.values():
        for constraint_name in expected_values:
            assert f"CONSTRAINT {constraint_name}" in upgrade.stdout
    for index_name in (
        "ix_customers_tenant_assigned_collector",
        "ix_payments_tenant_customer_date",
        "ix_risk_scores_tenant_customer_calculated",
        "ix_customer_notes_tenant_customer_deleted_created",
        "ix_recommendations_tenant_customer_created",
        "ix_draft_versions_tenant_recommendation_created",
        "ix_collection_tasks_tenant_created",
        "ix_collection_tasks_tenant_assigned_created",
        "ix_conversations_tenant_user_customer_created",
        "ix_messages_tenant_conversation_created",
        "ix_document_chunks_tenant_document",
        "ix_policy_rules_tenant_active",
        "ix_audit_logs_tenant_created",
        "ix_agent_runs_tenant_created",
    ):
        assert f"CREATE INDEX {index_name}" in upgrade.stdout

    downgrade = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "downgrade",
            "0010_integrity_checks_indexes:0009_audit_append_only",
            "--sql",
        ],
        cwd=BACKEND_DIR,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
    )
    assert downgrade.returncode == 0, downgrade.stderr
    assert "DROP INDEX ix_audit_logs_tenant_created" in downgrade.stdout
    assert "DROP CONSTRAINT ck_invoices_amount_positive" in downgrade.stdout
    assert "DROP CONSTRAINT ck_risk_scores_score_range" in downgrade.stdout
    assert (
        "DROP CONSTRAINT fk_promises_to_pay_tenant_customer_invoice_invoices"
        in downgrade.stdout
    )
    assert (
        "DROP CONSTRAINT fk_payments_tenant_customer_invoice_invoices"
        in downgrade.stdout
    )
    assert "DROP CONSTRAINT uq_invoices_tenant_customer_id" in downgrade.stdout


def test_migration_0010_refuses_mismatched_invoice_customers() -> None:
    migration_path = (
        BACKEND_DIR / "alembic" / "versions" / "0010_integrity_checks_and_indexes.py"
    )
    spec = importlib.util.spec_from_file_location(
        "integrity_checks_and_indexes_migration",
        migration_path,
    )
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    connection = Mock()
    connection.execute.return_value.first.side_effect = [
        ("tenant", "payment", "cust-2", "cust-1"),
    ]
    with pytest.raises(RuntimeError, match="payments contains rows"):
        migration._assert_no_mismatched_invoice_customers(connection)

    connection.execute.return_value.first.side_effect = [
        None,
        ("tenant", "promise", "cust-2", "cust-1"),
    ]
    with pytest.raises(RuntimeError, match="promises_to_pay contains rows"):
        migration._assert_no_mismatched_invoice_customers(connection)

    connection.execute.return_value.first.side_effect = [None, None]
    migration._assert_no_mismatched_invoice_customers(connection)


@pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="Set TEST_DATABASE_URL to run PostgreSQL migration integration tests.",
)
def test_migration_upgrade_and_downgrade_on_postgresql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import create_engine, inspect as inspect_database
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    database_url = os.environ["TEST_DATABASE_URL"]
    monkeypatch.setenv("DATABASE_URL", database_url)
    alembic_config = Config(str(ALEMBIC_CONFIG))

    command.upgrade(alembic_config, "head")
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            inspector = inspect_database(connection)
            assert set(EXPECTED_COLUMNS) <= set(inspector.get_table_names())
            assert (
                compare_metadata(
                    MigrationContext.configure(connection),
                    Base.metadata,
                )
                == []
            )
        command.downgrade(alembic_config, "base")
        with engine.connect() as connection:
            assert not set(EXPECTED_COLUMNS) & set(
                inspect_database(connection).get_table_names()
            )
    finally:
        engine.dispose()
