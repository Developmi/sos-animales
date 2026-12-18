"""Daily demand counters.

Revision ID: c3e9a5b7d1f4
Revises: b2d8f4a6c0e1
Create Date: 2026-12-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3e9a5b7d1f4"
down_revision: Union[str, Sequence[str], None] = "b2d8f4a6c0e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "demand_daily",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("metric", sa.String(30), nullable=False),
        sa.Column("dimension", sa.String(150), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("day", "metric", "dimension"),
    )


def downgrade() -> None:
    op.drop_table("demand_daily")
