"""phase 4 agent outputs

Every intermediate answer of a team condition (H-K): each seat's assessment, each deliberation
reply (with the revised assessment taken from it) and the aggregator's final answer. Nothing is
overwritten: one row per (evaluation, step, seat).

Revision ID: d5e8a1c2b3f4
Revises: c3d9e2f4a7b1
Create Date: 2026-12-08 22:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd5e8a1c2b3f4'
down_revision: Union[str, Sequence[str], None] = 'c3d9e2f4a7b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'agent_outputs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('evaluation_id', sa.Integer(), nullable=False),
        sa.Column('step', sa.String(length=30), nullable=False),
        sa.Column('seat', sa.Integer(), nullable=False),
        sa.Column('agent_id', sa.String(length=60), nullable=False),
        sa.Column('model_call_id', sa.Integer(), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('revised_text', sa.Text(), nullable=True),
        sa.Column('revised_heading_found', sa.Boolean(), nullable=True),
        sa.Column('truncated', sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(['evaluation_id'], ['evaluations.id'], name='fk_agent_outputs_evaluation_id', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['model_call_id'], ['model_calls.id'], name='fk_agent_outputs_model_call_id'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('evaluation_id', 'step', 'seat', name='uq_agent_outputs_evaluation_step_seat'),
    )
    op.create_index('ix_agent_outputs_evaluation_id', 'agent_outputs', ['evaluation_id'])


def downgrade() -> None:
    op.drop_index('ix_agent_outputs_evaluation_id', table_name='agent_outputs')
    op.drop_table('agent_outputs')
