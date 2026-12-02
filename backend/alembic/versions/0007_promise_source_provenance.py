"""Record promise provenance for new records.

Revision ID: 0007_promise_source_provenance
Revises: 0006_customer_memory_soft_delete
"""

from alembic import op
import sqlalchemy as sa


revision = "0007_promise_source_provenance"
down_revision = "0006_customer_memory_soft_delete"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "promises_to_pay",
        sa.Column("source", sa.Text(), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_promises_to_pay_source_allowed_values"),
        "promises_to_pay",
        "source IN ('ui', 'import')",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_promises_to_pay_source_allowed_values"),
        "promises_to_pay",
        type_="check",
    )
    op.drop_column("promises_to_pay", "source")
