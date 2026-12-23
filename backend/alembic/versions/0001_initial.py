"""Baseline schema + row-level security + application role.

Baseline snapshot built from the ORM metadata; every later change must be an explicit migration.

Security model
--------------
* The API/worker connect as `productos_app`, a NON-superuser role without BYPASSRLS.
* Every tenant table has FORCE ROW LEVEL SECURITY and one policy keyed on `app.current_org`.
* `app.system = 'on'` is reserved for the job queue, scheduler, signup and seeding code paths
  (see app/db.py::system_session). Request handlers acting for a user never set it.
* `audit_logs` is append-only for the application role (no UPDATE / DELETE grants).
"""
from alembic import op
import sqlalchemy as sa

from app import models
from app.config import settings

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

ORG = "nullif(current_setting('app.current_org', true), '')::uuid"
SYS = "current_setting('app.system', true) = 'on'"
USR = "nullif(current_setting('app.current_user', true), '')::uuid"


def _policy(table: str, expr: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    op.execute(f"CREATE POLICY tenant_isolation ON {table} USING ({expr}) WITH CHECK ({expr})")


def upgrade() -> None:
    bind = op.get_bind()
    if settings.use_pgvector:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    models.Base.metadata.create_all(bind=bind)

    if settings.use_pgvector:
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_signals_embedding ON signals USING hnsw (embedding vector_cosine_ops)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_chunks_embedding ON document_chunks USING hnsw (embedding vector_cosine_ops)"
        )

    # ---- application role (no superuser, no BYPASSRLS)
    pw = settings.app_db_password.replace("'", "''")
    op.execute(
        f"""
        DO $$ BEGIN
          IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'productos_app') THEN
            CREATE ROLE productos_app LOGIN PASSWORD '{pw}' NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE;
          END IF;
        END $$;
        """
    )
    db = bind.execute(sa.text("select current_database()")).scalar()
    op.execute(f'GRANT CONNECT ON DATABASE "{db}" TO productos_app')
    op.execute("GRANT USAGE ON SCHEMA public TO productos_app")
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO productos_app")
    op.execute("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO productos_app")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO productos_app")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO productos_app")
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_logs FROM productos_app")
    op.execute("REVOKE ALL ON alembic_version FROM productos_app")

    # ---- row level security
    plain = [t for t in models.TENANT_TABLES if t not in {"memberships"}]
    for t in plain:
        _policy(t, f"organization_id = {ORG} OR {SYS}")
    _policy("memberships", f"organization_id = {ORG} OR user_id = {USR} OR {SYS}")
    _policy(
        "organizations",
        f"id = {ORG} OR {SYS} OR id IN (SELECT organization_id FROM memberships WHERE user_id = {USR})",
    )


def downgrade() -> None:
    models.Base.metadata.drop_all(bind=op.get_bind())
