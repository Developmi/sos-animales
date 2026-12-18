"""report review status and signed tokens

Revision ID: d7c3e5f7a9b1
Revises: c6b2d4e6f8a9
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7c3e5f7a9b1"
down_revision: str | None = "c6b2d4e6f8a9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "community_updates",
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
    )
    op.add_column(
        "community_updates",
        sa.Column("flagged_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "community_updates",
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "signed_tokens",
        sa.Column("jti", sa.Uuid(), primary_key=True),
        sa.Column("purpose", sa.String(30), nullable=False),
        sa.Column("subject_type", sa.String(30), nullable=False),
        sa.Column("subject_id", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("signed_tokens")
    op.drop_column("community_updates", "resolved_at")
    op.drop_column("community_updates", "flagged_at")
    op.drop_column("community_updates", "status")
