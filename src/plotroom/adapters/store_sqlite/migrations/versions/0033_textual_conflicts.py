"""Keep exact comparison results and undelivered links separate from landing receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "conflict_comparisons",
        sa.Column("repository", sa.Text(), primary_key=True),
        sa.Column("pr", sa.Integer(), primary_key=True),
        sa.Column("peer", sa.Integer(), primary_key=True),
        sa.Column("head", sa.Text(), nullable=False),
        sa.Column("other", sa.Text(), nullable=False),
        sa.Column("context", sa.Text(), nullable=False),
        sa.Column("result", sa.Text(), nullable=False),
    )
    op.create_index("ix_conflict_advice", "conflict_comparisons", ["repository", "result"])
    op.create_table(
        "conflict_candidate",
        sa.Column("repository", sa.Text(), primary_key=True),
        sa.Column("pins", sa.Text(), nullable=False),
    )
    op.create_table(
        "conflict_pending",
        sa.Column("repository", sa.Text(), primary_key=True),
        sa.Column("waiting", sa.Integer(), primary_key=True),
        sa.Column("blocker", sa.Integer(), primary_key=True),
        sa.Column("candidate", sa.Text(), primary_key=True),
        sa.Column("waiting_head", sa.Text(), nullable=False),
        sa.Column("blocking_head", sa.Text(), nullable=False),
    )
    op.create_table(
        "conflict_landings",
        sa.Column("repository", sa.Text(), primary_key=True),
        sa.Column("waiting", sa.Integer(), primary_key=True),
        sa.Column("blocker", sa.Integer(), nullable=False),
        sa.Column("sha", sa.Text(), primary_key=True),
    )


def downgrade() -> None:
    for table in (
        "conflict_landings",
        "conflict_pending",
        "conflict_candidate",
        "conflict_comparisons",
    ):
        op.drop_table(table)
