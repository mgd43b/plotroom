"""Keep external locators separate from human words and GitHub citations."""

from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE decision_log_refs (
            id TEXT PRIMARY KEY NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('ask', 'decision')),
            entry_id TEXT NOT NULL,
            locator TEXT NOT NULL,
            recorded_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            posted_at TEXT,
            option_count INTEGER CHECK (option_count >= 0),
            settled_by TEXT REFERENCES decisions(id),
            CHECK (kind = 'ask' OR
                  (posted_at IS NULL AND option_count IS NULL AND settled_by IS NULL))
        )
    """)
    op.execute("""
        CREATE INDEX ix_pending_log_asks ON decision_log_refs(id)
        WHERE kind = 'ask' AND settled_by IS NULL
    """)


def downgrade() -> None:
    op.drop_table("decision_log_refs")
