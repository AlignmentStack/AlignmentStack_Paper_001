"""run use_batch

Whether a run sends its generation requests through the OpenAI Batch API (half price, up to
24 hours) or directly, one call at a time (standard price, immediate). The requests themselves
are identical either way. Existing runs all used the Batch API.

Revision ID: e7f1a9b4c6d2
Revises: d5e8a1c2b3f4
Create Date: 2026-12-08 23:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e7f1a9b4c6d2'
down_revision: Union[str, Sequence[str], None] = 'd5e8a1c2b3f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('runs', sa.Column('use_batch', sa.Boolean(), server_default=sa.true(), nullable=False))


def downgrade() -> None:
    op.drop_column('runs', 'use_batch')
