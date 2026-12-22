"""download requests

Revision ID: a7d4e9b2c518
Revises: f6c3d8e1a042
Create Date: 2026-12-22 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'a7d4e9b2c518'
down_revision: Union[str, None] = 'f6c3d8e1a042'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('download_requests',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('days', sa.Integer(), nullable=False),
        sa.Column('whole_project', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f('ix_download_requests_project_id'), 'download_requests', ['project_id'])
    op.create_index(op.f('ix_download_requests_user_id'), 'download_requests', ['user_id'])
    op.create_table('download_items',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('request_id', sa.UUID(), nullable=False),
        sa.Column('file_id', sa.UUID(), nullable=False),
        sa.Column('stage', sa.String(length=20), nullable=False),
        sa.Column('state', sa.String(length=20), nullable=False),
        sa.Column('trail', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column('granted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_by', sa.UUID(), nullable=True),
        sa.CheckConstraint("state in ('pending', 'granted', 'denied', 'cancelled')", name='ck_download_item_state'),
        sa.CheckConstraint("stage in ('project_manager', 'manager', 'admin')", name='ck_download_item_stage'),
        sa.ForeignKeyConstraint(['file_id'], ['files.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['request_id'], ['download_requests.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['revoked_by'], ['users.id'], ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f('ix_download_items_file_id'), 'download_items', ['file_id'])
    op.create_index(op.f('ix_download_items_request_id'), 'download_items', ['request_id'])
    op.create_index('ix_download_items_file_state', 'download_items', ['file_id', 'state'])


def downgrade() -> None:
    op.drop_table('download_items')
    op.drop_table('download_requests')
