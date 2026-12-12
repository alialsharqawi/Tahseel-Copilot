"""Enforce invoice-customer FKs, numeric/date CHECKs, and composite tenant indexes.

Revision ID: 0010_integrity_checks_indexes
Revises: 0009_audit_append_only
"""

from __future__ import annotations

from alembic import context, op
import sqlalchemy as sa

revision = "0010_integrity_checks_indexes"
down_revision = "0009_audit_append_only"
branch_labels = None
depends_on = None

COMPOSITE_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    (
        "ix_customers_tenant_assigned_collector",
        "customers",
        ["tenant_id", "assigned_collector"],
    ),
    (
        "ix_payments_tenant_customer_date",
        "payments",
        ["tenant_id", "customer_id", "payment_date"],
    ),
    (
        "ix_risk_scores_tenant_customer_calculated",
        "risk_scores",
        ["tenant_id", "customer_id", "calculated_at"],
    ),
    (
        "ix_customer_notes_tenant_customer_deleted_created",
        "customer_notes",
        ["tenant_id", "customer_id", "deleted_at", "created_at"],
    ),
    (
        "ix_recommendations_tenant_customer_created",
        "recommendations",
        ["tenant_id", "customer_id", "created_at"],
    ),
    (
        "ix_draft_versions_tenant_recommendation_created",
        "draft_versions",
        ["tenant_id", "recommendation_id", "created_at"],
    ),
    (
        "ix_collection_tasks_tenant_created",
        "collection_tasks",
        ["tenant_id", "created_at"],
    ),
    (
        "ix_collection_tasks_tenant_assigned_created",
        "collection_tasks",
        ["tenant_id", "assigned_to", "created_at"],
    ),
    (
        "ix_conversations_tenant_user_customer_created",
        "conversations",
        ["tenant_id", "user_id", "customer_id", "created_at"],
    ),
    (
        "ix_messages_tenant_conversation_created",
        "messages",
        ["tenant_id", "conversation_id", "created_at"],
    ),
    (
        "ix_document_chunks_tenant_document",
        "document_chunks",
        ["tenant_id", "document_id"],
    ),
    (
        "ix_policy_rules_tenant_active",
        "policy_rules",
        ["tenant_id", "active"],
    ),
    (
        "ix_audit_logs_tenant_created",
        "audit_logs",
        ["tenant_id", "created_at"],
    ),
    (
        "ix_agent_runs_tenant_created",
        "agent_runs",
        ["tenant_id", "created_at"],
    ),
)

VALUE_CHECKS: tuple[tuple[str, str, str], ...] = (
    ("ck_invoices_amount_positive", "invoices", "amount > 0"),
    ("ck_invoices_paid_amount_non_negative", "invoices", "paid_amount >= 0"),
    (
        "ck_invoices_due_date_on_or_after_invoice_date",
        "invoices",
        "due_date >= invoice_date",
    ),
    ("ck_payments_amount_positive", "payments", "amount > 0"),
    (
        "ck_promises_to_pay_promised_amount_positive",
        "promises_to_pay",
        "promised_amount > 0",
    ),
    ("ck_risk_scores_score_range", "risk_scores", "score >= 0 AND score <= 100"),
)


def _assert_no_mismatched_invoice_customers(connection: sa.Connection) -> None:
    """Abort online migration cleanly if any payment/promise mismatches its invoice customer."""
    for table_name in ("payments", "promises_to_pay"):
        mismatch = connection.execute(
            sa.text(
                f"SELECT t.tenant_id, t.id, t.customer_id, i.customer_id "
                f"FROM {table_name} AS t "
                f"JOIN invoices AS i "
                f"ON i.tenant_id = t.tenant_id AND i.id = t.invoice_id "
                f"WHERE t.customer_id <> i.customer_id "
                f"LIMIT 1"
            )
        ).first()
        if mismatch is not None:
            raise RuntimeError(
                f"Cannot apply migration 0010: {table_name} contains rows whose "
                "customer_id does not match the linked invoice customer_id; "
                "mismatched records require manual review."
            )


def upgrade() -> None:
    if not context.is_offline_mode():
        _assert_no_mismatched_invoice_customers(op.get_bind())

    op.create_unique_constraint(
        "uq_invoices_tenant_customer_id",
        "invoices",
        ["tenant_id", "customer_id", "id"],
    )
    op.create_foreign_key(
        "fk_payments_tenant_customer_invoice_invoices",
        "payments",
        "invoices",
        ["tenant_id", "customer_id", "invoice_id"],
        ["tenant_id", "customer_id", "id"],
    )
    op.create_foreign_key(
        "fk_promises_to_pay_tenant_customer_invoice_invoices",
        "promises_to_pay",
        "invoices",
        ["tenant_id", "customer_id", "invoice_id"],
        ["tenant_id", "customer_id", "id"],
    )

    for constraint_name, table_name, condition in VALUE_CHECKS:
        op.create_check_constraint(op.f(constraint_name), table_name, condition)

    for index_name, table_name, columns in COMPOSITE_INDEXES:
        op.create_index(index_name, table_name, columns, unique=False)


def downgrade() -> None:
    for index_name, table_name, _columns in reversed(COMPOSITE_INDEXES):
        op.drop_index(index_name, table_name=table_name)

    for constraint_name, table_name, _condition in reversed(VALUE_CHECKS):
        op.drop_constraint(op.f(constraint_name), table_name, type_="check")

    op.drop_constraint(
        "fk_promises_to_pay_tenant_customer_invoice_invoices",
        "promises_to_pay",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_payments_tenant_customer_invoice_invoices",
        "payments",
        type_="foreignkey",
    )
    op.drop_constraint(
        "uq_invoices_tenant_customer_id",
        "invoices",
        type_="unique",
    )
