"""add foto_thumb_url to animal_profiles

Revision ID: b5a1c3d4e5f7
Revises: 04383ed9c0b4
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b5a1c3d4e5f7"
down_revision: str | Sequence[str] | None = "04383ed9c0b4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "animal_profiles",
        sa.Column("foto_thumb_url", sa.String(length=500), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("animal_profiles", "foto_thumb_url")
