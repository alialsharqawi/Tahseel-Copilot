"""Add soft deletion to payment promises.

Revision ID: 0006_customer_memory_soft_delete
Revises: 0005_agent_run_cost_precision
"""

from alembic import context, op
import sqlalchemy as sa


revision = "0006_customer_memory_soft_delete"
down_revision = "0005_agent_run_cost_precision"
branch_labels = None
depends_on = None


def _assert_no_active_duplicate_promises(connection) -> None:
    duplicate = connection.execute(
        sa.text(
            """
            SELECT tenant_id, invoice_id
            FROM promises_to_pay
            WHERE deleted_at IS NULL
            GROUP BY tenant_id, invoice_id
            HAVING count(*) > 1
            LIMIT 1
            """
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError(
            "Cannot enforce one active promise per tenant and invoice: "
            "existing duplicate records require manual review."
        )


def upgrade() -> None:
    op.add_column(
        "promises_to_pay",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    if not context.is_offline_mode():
        _assert_no_active_duplicate_promises(op.get_bind())
    op.create_index(
        "ix_promises_to_pay_tenant_customer_deleted",
        "promises_to_pay",
        ["tenant_id", "customer_id", "deleted_at"],
    )
    op.create_index(
        "uq_promises_to_pay_tenant_invoice_active",
        "promises_to_pay",
        ["tenant_id", "invoice_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_promises_to_pay_tenant_invoice_active",
        table_name="promises_to_pay",
    )
    op.drop_index(
        "ix_promises_to_pay_tenant_customer_deleted",
        table_name="promises_to_pay",
    )
    op.drop_column("promises_to_pay", "deleted_at")
