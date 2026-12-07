"""Allow a new promise per invoice once prior promises are no longer pending.

Revision ID: 0008_promise_pending_unique
Revises: 0007_promise_source_provenance
"""

from alembic import op
import sqlalchemy as sa


revision = "0008_promise_pending_unique"
down_revision = "0007_promise_source_provenance"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "uq_promises_to_pay_tenant_invoice_active",
        table_name="promises_to_pay",
    )
    op.create_index(
        "uq_promises_to_pay_tenant_invoice_active",
        "promises_to_pay",
        ["tenant_id", "invoice_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL AND status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_promises_to_pay_tenant_invoice_active",
        table_name="promises_to_pay",
    )
    op.create_index(
        "uq_promises_to_pay_tenant_invoice_active",
        "promises_to_pay",
        ["tenant_id", "invoice_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
