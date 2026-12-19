"""Persist candidate identities, ordered membership and queue transitions."""

import sqlalchemy as sa
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "trains",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("repository", sa.Text(), nullable=False),
        sa.Column("branch", sa.Text(), nullable=False),
        sa.Column("candidate_sha", sa.Text(), nullable=False),
        sa.Column("base_sha", sa.Text(), nullable=False),
        sa.Column("predecessor", sa.Text()),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("max_size", sa.Integer(), nullable=False),
        sa.Column("max_depth", sa.Integer(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("result_id", sa.Text()),
        sa.Column("passed", sa.Boolean()),
        sa.Column("failed_pr", sa.Integer()),
        sa.UniqueConstraint("repository", "candidate_sha"),
        sa.UniqueConstraint("repository", "result_id"),
    )
    op.create_index("ix_train_state", "trains", ["repository", "state"])
    op.create_table(
        "train_members",
        sa.Column("train_id", sa.Integer(), sa.ForeignKey("trains.id"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("pr", sa.Integer(), nullable=False),
        sa.Column("head_sha", sa.Text(), nullable=False),
        sa.Column("disposition", sa.Text(), nullable=False),
        sa.UniqueConstraint("train_id", "pr"),
    )
    op.create_index("ix_train_members_pr", "train_members", ["pr", "train_id"])


def downgrade() -> None:
    op.drop_table("train_members")
    op.drop_table("trains")
