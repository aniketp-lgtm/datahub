"""file explorer: folder dates and trash, who last changed a file

Revision ID: e5b2c7d9f031
Revises: d9a1b3c5e702
Create Date: 2026-12-22 09:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'e5b2c7d9f031'
down_revision: Union[str, None] = 'd9a1b3c5e702'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    now = sa.text("now()")
    op.add_column('folders', sa.Column('created_at', sa.DateTime(timezone=True), server_default=now, nullable=False))
    op.add_column('folders', sa.Column('updated_at', sa.DateTime(timezone=True), server_default=now, nullable=False))
    op.add_column('folders', sa.Column('updated_by', sa.UUID(), nullable=True))
    op.add_column('folders', sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('folders', sa.Column('deleted_by', sa.UUID(), nullable=True))
    op.add_column('folders', sa.Column('trash_batch', sa.UUID(), nullable=True))
    op.create_index(op.f('ix_folders_trash_batch'), 'folders', ['trash_batch'], unique=False)
    op.create_foreign_key(None, 'folders', 'users', ['updated_by'], ['id'], ondelete='RESTRICT')
    op.create_foreign_key(None, 'folders', 'users', ['deleted_by'], ['id'], ondelete='RESTRICT')
    op.add_column('files', sa.Column('updated_by', sa.UUID(), nullable=True))
    op.add_column('files', sa.Column('trash_batch', sa.UUID(), nullable=True))
    op.create_index(op.f('ix_files_trash_batch'), 'files', ['trash_batch'], unique=False)
    op.create_foreign_key(None, 'files', 'users', ['updated_by'], ['id'], ondelete='RESTRICT')


def downgrade() -> None:
    op.drop_constraint('files_updated_by_fkey', 'files', type_='foreignkey')
    op.drop_index(op.f('ix_files_trash_batch'), table_name='files')
    op.drop_column('files', 'trash_batch')
    op.drop_column('files', 'updated_by')
    op.drop_constraint('folders_deleted_by_fkey', 'folders', type_='foreignkey')
    op.drop_constraint('folders_updated_by_fkey', 'folders', type_='foreignkey')
    op.drop_index(op.f('ix_folders_trash_batch'), table_name='folders')
    for c in ('trash_batch', 'deleted_by', 'deleted_at', 'updated_by', 'updated_at', 'created_at'):
        op.drop_column('folders', c)
