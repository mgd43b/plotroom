"""Explicit urgent sends and monitor baselines. Ordinary sends acquire no deadline."""

import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "urgent_pickups",
        sa.Column("message", sa.Text, primary_key=True),
        sa.Column("lane", sa.Text, sa.ForeignKey("lanes.id"), nullable=False),
        sa.Column("worker", sa.Text, nullable=False),
        sa.Column("items", sa.Text, nullable=False),
        sa.Column("deadline", sa.Text, nullable=False),
        sa.Column(
            "action_key", sa.Text, sa.ForeignKey("actions.action_key"), unique=True, nullable=False
        ),
        sa.Column("repository", sa.Text),
        sa.Column("channel", sa.Text),
        sa.Column("destination", sa.Text),
        sa.Column("board", sa.Text),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("retry_at", sa.Text),
        sa.Column("picked_up_at", sa.Text),
        sa.Column("miss_item", sa.Text, sa.ForeignKey("next_items.id")),
        sa.CheckConstraint("attempts >= 0 AND json_valid(items)"),
    )
    op.create_index(
        "ix_pickup_deadline",
        "urgent_pickups",
        ["deadline", "message"],
        sqlite_where=sa.text(
            "picked_up_at IS NULL AND (miss_item IS NULL OR retry_at IS NOT NULL)"
        ),
    )
    op.create_index("ix_pickup_lane", "urgent_pickups", ["lane", "picked_up_at"])
    op.create_table(
        "lane_monitors",
        sa.Column("lane", sa.Text, sa.ForeignKey("lanes.id"), primary_key=True),
        sa.Column("worker", sa.Text, nullable=False),
        sa.Column("since", sa.Text, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("lane_monitors")
    op.drop_table("urgent_pickups")
