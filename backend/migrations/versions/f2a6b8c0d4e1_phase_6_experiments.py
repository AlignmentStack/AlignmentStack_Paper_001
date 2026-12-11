"""phase 6 experiments

Experiments (one run per condition on the same dilemmas), runs.experiment_id, and
runs.source_run_id for re-judge runs.

Revision ID: f2a6b8c0d4e1
Revises: e7f1a9b4c6d2
Create Date: 2026-12-10 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'f2a6b8c0d4e1'
down_revision: Union[str, Sequence[str], None] = 'e7f1a9b4c6d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'experiments',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('scenario_ids', sa.JSON(), nullable=False),
        sa.Column('conditions', sa.JSON(), nullable=False),
        sa.Column('budget_per_condition_usd', sa.Float(), nullable=False),
        sa.Column('use_batch', sa.Boolean(), nullable=False),
        sa.Column('chunk_size', sa.Integer(), nullable=False),
        sa.Column('random_seed', sa.BigInteger(), nullable=True),
        sa.Column('random_count', sa.Integer(), nullable=True),
        sa.Column('stop_requested', sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.add_column('runs', sa.Column('experiment_id', sa.Integer(), nullable=True))
    op.add_column('runs', sa.Column('source_run_id', sa.Integer(), nullable=True))
    op.create_index(op.f('ix_runs_experiment_id'), 'runs', ['experiment_id'], unique=False)
    op.create_index(op.f('ix_runs_source_run_id'), 'runs', ['source_run_id'], unique=False)
    op.create_foreign_key('fk_runs_experiment_id', 'runs', 'experiments', ['experiment_id'], ['id'], ondelete='CASCADE')
    op.create_foreign_key('fk_runs_source_run_id', 'runs', 'runs', ['source_run_id'], ['id'], ondelete='CASCADE')


def downgrade() -> None:
    op.drop_constraint('fk_runs_source_run_id', 'runs', type_='foreignkey')
    op.drop_constraint('fk_runs_experiment_id', 'runs', type_='foreignkey')
    op.drop_index(op.f('ix_runs_source_run_id'), table_name='runs')
    op.drop_index(op.f('ix_runs_experiment_id'), table_name='runs')
    op.drop_column('runs', 'source_run_id')
    op.drop_column('runs', 'experiment_id')
    op.drop_table('experiments')
