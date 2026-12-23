"""master sheet: companies view

Revision ID: f4d0e6a8b395
Revises: e2b8c4d9f163
Create Date: 2026-12-23 20:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'f4d0e6a8b395'
down_revision: Union[str, None] = 'e2b8c4d9f163'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('master_sheets', sa.Column('company_columns', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False))
    op.add_column('master_sheets', sa.Column('company_rows', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False))
    op.add_column('master_sheets', sa.Column('company_members', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False))


def downgrade() -> None:
    op.drop_column('master_sheets', 'company_members')
    op.drop_column('master_sheets', 'company_rows')
    op.drop_column('master_sheets', 'company_columns')
