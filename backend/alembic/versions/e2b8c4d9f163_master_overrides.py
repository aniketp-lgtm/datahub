"""master column choices

Revision ID: e2b8c4d9f163
Revises: d1a7b3c8e952
Create Date: 2026-12-23 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'e2b8c4d9f163'
down_revision: Union[str, None] = 'd1a7b3c8e952'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('master_overrides',
        sa.Column('project_id', sa.UUID(), nullable=False),
        sa.Column('column_norm', sa.String(length=300), nullable=False),
        sa.Column('field', sa.String(length=30), nullable=False),
        sa.Column('set_by', sa.UUID(), nullable=True),
        sa.Column('set_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['set_by'], ['users.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('project_id', 'column_norm'))


def downgrade() -> None:
    op.drop_table('master_overrides')
