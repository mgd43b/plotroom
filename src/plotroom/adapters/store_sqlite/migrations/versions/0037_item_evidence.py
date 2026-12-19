"""Track independent work-item requirements without converting checklist history."""

from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE evidence_requirements (
         work_item TEXT NOT NULL, version INTEGER NOT NULL,
         kind TEXT NOT NULL, environment TEXT NOT NULL,
         route TEXT NOT NULL, minimum_release TEXT, position INTEGER NOT NULL,
         PRIMARY KEY (work_item, version, kind, environment)
        )
    """)
    op.execute("""
        CREATE TABLE evidence_receipts (
         work_item TEXT NOT NULL, version INTEGER NOT NULL,
         kind TEXT NOT NULL, environment TEXT NOT NULL,
         sequence INTEGER NOT NULL, lane TEXT NOT NULL, role TEXT NOT NULL, passed INTEGER NOT NULL,
         reference TEXT NOT NULL, release TEXT, reason TEXT, observed_at TEXT NOT NULL,
         PRIMARY KEY (work_item, version, kind, environment, sequence),
         FOREIGN KEY (work_item, version, kind, environment)
           REFERENCES evidence_requirements(work_item, version, kind, environment)
        )
    """)
    op.execute("""
        CREATE TABLE evidence_releases (
         environment TEXT NOT NULL, lane TEXT NOT NULL, release TEXT NOT NULL, role TEXT NOT NULL,
         observed_at TEXT NOT NULL, PRIMARY KEY (environment, lane, release)
        )
    """)
    op.execute("""
        CREATE TABLE evidence_requests (
         work_item TEXT NOT NULL, version INTEGER NOT NULL,
         kind TEXT NOT NULL, environment TEXT NOT NULL,
         release TEXT, PRIMARY KEY (work_item, version, kind, environment),
         FOREIGN KEY (work_item, version, kind, environment)
           REFERENCES evidence_requirements(work_item, version, kind, environment)
        )
    """)

    op.create_index("ix_evidence_route", "evidence_requirements", ["route", "work_item"])
    op.create_index("ix_routes_lane", "routes", ["lane", "action_kind"])
    op.execute("""
        CREATE INDEX ix_evidence_gap_assignment
        ON next_items(json_extract(context, '$.assignment'), json_extract(context, '$.work_item'))
        WHERE kind = 'evidence_gap' AND state != 'closed'
    """)


def downgrade() -> None:
    op.drop_index("ix_evidence_gap_assignment", table_name="next_items")
    op.drop_index("ix_routes_lane", table_name="routes")
    op.drop_table("evidence_requests")
    op.drop_table("evidence_releases")
    op.drop_table("evidence_receipts")
    op.drop_table("evidence_requirements")
