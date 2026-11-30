"""Keep sub-cent model usage costs in agent runs.

Revision ID: 0005_agent_run_cost_precision
Revises: 0004_document_duplicate_guard
"""

from alembic import op
import sqlalchemy as sa

revision = "0005_agent_run_cost_precision"
down_revision = "0004_document_duplicate_guard"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "agent_runs",
        "cost_estimate",
        existing_type=sa.Numeric(10, 4),
        type_=sa.Numeric(12, 8),
        existing_nullable=True,
    )


def downgrade() -> None:
    op.alter_column(
        "agent_runs",
        "cost_estimate",
        existing_type=sa.Numeric(12, 8),
        type_=sa.Numeric(10, 4),
        existing_nullable=True,
    )
