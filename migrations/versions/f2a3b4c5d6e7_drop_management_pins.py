"""drop management pins

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6

The downgrade brings the columns back empty: the hashes are gone for good.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f2a3b4c5d6e7"
down_revision: str | Sequence[str] | None = "e1f2a3b4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("animal_profiles", "pin_hash")
    op.drop_column("campaigns", "pin_hash")


def downgrade() -> None:
    for table in ("animal_profiles", "campaigns"):
        op.add_column(
            table, sa.Column("pin_hash", sa.String(length=255), nullable=True)
        )
