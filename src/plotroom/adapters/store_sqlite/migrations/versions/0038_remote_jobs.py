"""Track worker-owned jobs without adopting existing run reports."""

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE remote_jobs (
        project TEXT NOT NULL, request TEXT NOT NULL, lane TEXT NOT NULL, worker TEXT NOT NULL,
        host TEXT NOT NULL, name TEXT NOT NULL, root TEXT NOT NULL,
        job_id TEXT NOT NULL UNIQUE, dispatched_at TEXT, instance TEXT,
        observation TEXT NOT NULL, observed_at TEXT, receipt TEXT, collected_at TEXT,
        attempts INTEGER NOT NULL, retry_at TEXT,
        PRIMARY KEY(project, request))
    """)
    op.execute("""
        CREATE TABLE remote_cancels (
        project TEXT NOT NULL, cancel_id TEXT NOT NULL, request TEXT NOT NULL, state TEXT NOT NULL,
        requested_at TEXT NOT NULL, expires_at TEXT,
        PRIMARY KEY(project, cancel_id),
        FOREIGN KEY(project, request) REFERENCES remote_jobs(project, request))
    """)
    op.create_index("ix_remote_jobs_due", "remote_jobs", ["project", "retry_at", "request"])
    op.create_index("ix_remote_jobs_lane", "remote_jobs", ["project", "lane", "worker", "request"])
    op.create_index("ix_remote_cancel_job", "remote_cancels", ["project", "request", "state"])
    op.execute("""
        CREATE UNIQUE INDEX ix_remote_cancel_active ON remote_cancels(project, request)
        WHERE state IN ('pending', 'dispatched', 'canceled')
    """)


def downgrade() -> None:
    op.drop_table("remote_cancels")
    op.drop_table("remote_jobs")
