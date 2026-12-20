"""Seek by history position and by pending ask ID without changing ledger rows."""

import sqlalchemy as sa
from alembic import op

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_decisions_created", "decisions", ["created_at", "id"])
    op.create_index("ix_human_asks_created", "human_asks", ["created_at", "id"])
    op.create_index("ix_log_refs_created", "decision_log_refs", ["kind", "created_at", "id"])
    op.create_index(
        "ix_pending_human_asks",
        "human_asks",
        ["repository", "id"],
        sqlite_where=sa.text("settled_by IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_pending_human_asks", table_name="human_asks")
    op.drop_index("ix_log_refs_created", table_name="decision_log_refs")
    op.drop_index("ix_human_asks_created", table_name="human_asks")
    op.drop_index("ix_decisions_created", table_name="decisions")
