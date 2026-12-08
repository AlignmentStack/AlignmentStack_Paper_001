"""phase 3 random run selection

Records how a run's dilemmas were chosen when they were drawn at random: the seed and the
number drawn. With the seed, anyone can re-draw the same sample from the eligible list.
NULL for runs whose dilemmas were listed explicitly or were all eligible dilemmas.

Revision ID: c3d9e2f4a7b1
Revises: ba6d61a1236f
Create Date: 2026-12-08 20:20:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c3d9e2f4a7b1'
down_revision: Union[str, Sequence[str], None] = 'ba6d61a1236f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('runs', sa.Column('random_seed', sa.BigInteger(), nullable=True))
    op.add_column('runs', sa.Column('random_count', sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column('runs', 'random_count')
    op.drop_column('runs', 'random_seed')
