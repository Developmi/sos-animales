"""Organization description and logo.

Revision ID: b2d8f4a6c0e1
Revises: a1c9e7b3d5f2
Create Date: 2026-12-18
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b2d8f4a6c0e1"
down_revision: Union[str, Sequence[str], None] = "a1c9e7b3d5f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("description", sa.Text(), nullable=True))
    op.add_column("sources", sa.Column("logo_url", sa.String(500), nullable=True))


def downgrade() -> None:
    # Unconfirmed registrations did not exist before this block
    op.execute("UPDATE sources SET status = 'pending' WHERE status = 'unconfirmed'")
    op.drop_column("sources", "logo_url")
    op.drop_column("sources", "description")
