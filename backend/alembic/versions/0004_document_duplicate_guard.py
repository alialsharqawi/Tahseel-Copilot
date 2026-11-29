"""Prevent duplicate policy documents within a tenant.

Revision ID: 0004_document_duplicate_guard
Revises: 0003_unique_tenant_user_email
"""

from alembic import op

revision = "0004_document_duplicate_guard"
down_revision = "0003_unique_tenant_user_email"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_documents_tenant_name_type_effective_date",
        "documents",
        ["tenant_id", "name", "type", "effective_date"],
        unique=True,
        postgresql_where="effective_date IS NOT NULL",
    )
    op.create_index(
        "uq_documents_tenant_name_type_null_effective_date",
        "documents",
        ["tenant_id", "name", "type"],
        unique=True,
        postgresql_where="effective_date IS NULL",
    )


def downgrade() -> None:
    op.drop_index(
        "uq_documents_tenant_name_type_null_effective_date",
        table_name="documents",
    )
    op.drop_index(
        "uq_documents_tenant_name_type_effective_date",
        table_name="documents",
    )
