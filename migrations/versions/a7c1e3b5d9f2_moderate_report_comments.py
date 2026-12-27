"""Moderate visitor comments on community reports.

Every existing report that has text becomes pending; nothing is deleted. Running the
statements again changes nothing.

Revision ID: a7c1e3b5d9f2
Revises: e5a7c9d1f3b6
Create Date: 2026-12-27
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7c1e3b5d9f2"
down_revision: Union[str, Sequence[str], None] = "e5a7c9d1f3b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "community_updates",
        sa.Column("note_status", sa.String(10), nullable=False, server_default="none"),
    )
    op.add_column(
        "community_updates",
        sa.Column("note_reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "community_updates", sa.Column("review_reason", sa.String(200), nullable=True)
    )
    op.add_column(
        "community_updates",
        sa.Column("admin_notified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE community_updates SET note_status = 'pending' "
        "WHERE note IS NOT NULL AND btrim(note) <> '' AND note_status = 'none'"
    )


def downgrade() -> None:
    op.drop_column("community_updates", "admin_notified_at")
    op.drop_column("community_updates", "review_reason")
    op.drop_column("community_updates", "note_reviewed_at")
    op.drop_column("community_updates", "note_status")
