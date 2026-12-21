"""user settings

Revision ID: a1c9e4d27b30
Revises: 70cc8abd950c
Create Date: 2026-12-21 06:31:15.284695

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'a1c9e4d27b30'
down_revision: Union[str, None] = '70cc8abd950c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    text_default = dict(nullable=False, server_default="")
    op.add_column('access_requests', sa.Column('reason', sa.String(length=500), **text_default))
    op.add_column('users', sa.Column('phone', sa.String(length=40), **text_default))
    op.add_column('users', sa.Column('job_title', sa.String(length=200), **text_default))
    op.add_column('users', sa.Column('avatar_key', sa.String(length=300), nullable=True))
    for name in ('avatar_updated_at', 'last_login_at', 'prev_login_at', 'password_changed_at', 'sessions_valid_from'):
        op.add_column('users', sa.Column(name, sa.DateTime(timezone=True), nullable=True))
    op.add_column('users', sa.Column('prefs', postgresql.JSONB(astext_type=sa.Text()), nullable=False,
                                     server_default=sa.text("'{}'::jsonb")))


def downgrade() -> None:
    op.drop_column('users', 'prefs')
    op.drop_column('users', 'sessions_valid_from')
    op.drop_column('users', 'password_changed_at')
    op.drop_column('users', 'prev_login_at')
    op.drop_column('users', 'last_login_at')
    op.drop_column('users', 'avatar_updated_at')
    op.drop_column('users', 'avatar_key')
    op.drop_column('users', 'job_title')
    op.drop_column('users', 'phone')
    op.drop_column('access_requests', 'reason')
