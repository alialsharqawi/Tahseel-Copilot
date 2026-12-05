"""Add the append-only audit role and one active task per recommendation.

Revision ID: 0008_audit_append_only
Revises: 0007_promise_source_provenance
"""

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import op

revision = "0008_audit_append_only"
down_revision = "0007_promise_source_provenance"
branch_labels = None
depends_on = None

APP_ROLE = "tahseel_app"
APP_ROLE_PASSWORD_ENV = "TAHSEEL_APP_DB_PASSWORD"
PENDING_TASK_INDEX = "uq_collection_tasks_tenant_recommendation_pending"


def _quoted_role_password(password: str) -> str:
    """Quote a password literal for an online ALTER ROLE statement."""
    if "\x00" in password:
        raise ValueError("The application database password cannot contain NUL.")
    return "'" + password.replace("'", "''") + "'"


def upgrade() -> None:
    op.create_index(
        PENDING_TASK_INDEX,
        "collection_tasks",
        ["tenant_id", "recommendation_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )

    # The runtime role must never be a superuser, bypass row-level security, or
    # own the tables it reads. It exists so table privileges, not application
    # code alone, enforce append-only audit history.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}'
            ) THEN
                CREATE ROLE {APP_ROLE}
                    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                    NOREPLICATION NOBYPASSRLS;
            ELSE
                ALTER ROLE {APP_ROLE}
                    LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                    NOREPLICATION NOBYPASSRLS;
            END IF;
        END
        $$;
        """
    )

    password = os.getenv(APP_ROLE_PASSWORD_ENV, "")
    if password and not op.get_context().as_sql:
        # Offline SQL rendering intentionally omits secrets. Set the role
        # password separately when applying rendered SQL.
        op.execute(f"ALTER ROLE {APP_ROLE} PASSWORD {_quoted_role_password(password)}")

    op.execute(
        f"""
        DO $$
        BEGIN
            EXECUTE format(
                'GRANT CONNECT ON DATABASE %I TO {APP_ROLE}',
                current_database()
            );
        END
        $$;
        """
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"REVOKE CREATE ON SCHEMA public FROM {APP_ROLE}")
    op.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE "
        f"ON ALL TABLES IN SCHEMA public TO {APP_ROLE}"
    )
    op.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")

    # Audit history is append-only at the database layer. Remove every
    # privilege, then grant back only the two the application needs.
    op.execute(f"REVOKE ALL PRIVILEGES ON audit_logs FROM {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT ON audit_logs TO {APP_ROLE}")
    # The runtime has no business reading or writing migration bookkeeping.
    op.execute(f"REVOKE ALL PRIVILEGES ON alembic_version FROM {APP_ROLE}")

    # Keep future tables usable by the runtime without repeating grants in every
    # migration. audit_logs already exists and stays protected above.
    op.execute(
        f"""
        DO $$
        BEGIN
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}',
                current_user
            );
            EXECUTE format(
                'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                'GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE}',
                current_user
            );
        END
        $$;
        """
    )


def downgrade() -> None:
    op.drop_index(PENDING_TASK_INDEX, table_name="collection_tasks")

    # The role is cluster-wide, so a downgrade only revokes its privileges in
    # this database. Dropping it here would fail whenever the role still has
    # grants in another database on the same cluster. Operators who want the
    # login gone must revoke it in every database first, then DROP ROLE.
    #
    # Do not use DROP OWNED BY here: it can drop objects owned by the role and
    # requires the migration user to be a member of the role. The explicit
    # revokes below cover every grant this migration creates.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}'
            ) THEN
                EXECUTE format(
                    'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                    'REVOKE ALL ON TABLES FROM {APP_ROLE}',
                    current_user
                );
                EXECUTE format(
                    'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public '
                    'REVOKE ALL ON SEQUENCES FROM {APP_ROLE}',
                    current_user
                );
                REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public
                    FROM {APP_ROLE};
                REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public
                    FROM {APP_ROLE};
                REVOKE ALL PRIVILEGES ON SCHEMA public FROM {APP_ROLE};
                EXECUTE format(
                    'REVOKE ALL PRIVILEGES ON DATABASE %I FROM {APP_ROLE}',
                    current_database()
                );
            END IF;
        END
        $$;
        """
    )
