"""search history

Revision ID: f6c3d8e1a042
Revises: e5b2c7d9f031
Create Date: 2026-12-22 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'f6c3d8e1a042'
down_revision: Union[str, None] = 'e5b2c7d9f031'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('search_history',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('query', sa.String(length=200), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=True),
        sa.Column('uses', sa.Integer(), nullable=False),
        sa.Column('last_used_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_search_history_user', 'search_history', ['user_id', 'last_used_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_search_history_user', table_name='search_history')
    op.drop_table('search_history')
