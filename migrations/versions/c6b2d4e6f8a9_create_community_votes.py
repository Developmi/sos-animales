"""create community_votes

Revision ID: c6b2d4e6f8a9
Revises: b5a1c3d4e5f7
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c6b2d4e6f8a9"
down_revision: str | None = "b5a1c3d4e5f7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "community_votes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "update_id",
            sa.Integer(),
            sa.ForeignKey("community_updates.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("voter_key", sa.String(64), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "net",
                "cookie",
                name="community_vote_kind",
                native_enum=False,
                create_constraint=True,
            ),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("update_id", "voter_key", name="uq_community_vote_voter"),
    )


def downgrade() -> None:
    op.drop_table("community_votes")
