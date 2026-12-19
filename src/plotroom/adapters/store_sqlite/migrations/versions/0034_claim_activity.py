"""Explicit claim links and activity. Existing claims retain unknown ownership links."""

import sqlalchemy as sa
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "claim_links",
        sa.Column("lane", sa.Text, primary_key=True),
        sa.Column("glob", sa.Text, primary_key=True),
        sa.Column("item", sa.Text, primary_key=True),
        sa.Column("branch", sa.Text, primary_key=True),
        sa.Column("linked_at", sa.Text, nullable=False),
        sa.ForeignKeyConstraint(
            ["lane", "glob"], ["lane_claims.lane", "lane_claims.glob"], ondelete="CASCADE"
        ),
    )
    op.create_table(
        "item_activity",
        sa.Column("lane", sa.Text, sa.ForeignKey("lanes.id"), primary_key=True),
        sa.Column("item", sa.Text, primary_key=True),
        sa.Column("repository", sa.Text),
        sa.Column("worker", sa.Text, nullable=False),
        sa.Column("last_seq", sa.Integer, nullable=False),
        sa.Column("heartbeat_at", sa.Text),
        sa.Column("message_at", sa.Text),
        sa.Column("unpushed", sa.Boolean, nullable=False),
    )
    op.create_table(
        "branch_activity",
        sa.Column("repository", sa.Text, primary_key=True),
        sa.Column("branch", sa.Text, primary_key=True),
        sa.Column("as_of", sa.Text, nullable=False),
        sa.Column("head_sha", sa.Text),
        sa.Column("open_pulls", sa.Text),
        sa.Column("quiet_since", sa.Text),
    )


def downgrade() -> None:
    op.drop_table("branch_activity")
    op.drop_table("item_activity")
    op.drop_table("claim_links")
