"""Animals expire and their organizations are warned before that.

Revision ID: a1c9e7b3d5f2
Revises: f2a3b4c5d6e7
Create Date: 2026-12-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1c9e7b3d5f2"
down_revision: Union[str, Sequence[str], None] = "f2a3b4c5d6e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "animal_profiles",
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "animal_profiles",
        sa.Column("renewal_notified_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Existing animals get a full period from their publication
    op.execute(
        "UPDATE animal_profiles "
        "SET expires_at = COALESCE(created_at, now()) + INTERVAL '60 days'"
    )
    op.alter_column("animal_profiles", "expires_at", nullable=False)


def downgrade() -> None:
    op.execute(
        "UPDATE animal_profiles SET status = 'inactive' WHERE status = 'expired'"
    )
    op.drop_column("animal_profiles", "renewal_notified_at")
    op.drop_column("animal_profiles", "expires_at")
