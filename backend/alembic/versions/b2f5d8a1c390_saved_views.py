"""Saved filter views.

Revision ID: b2f5d8a1c390
Revises: a7c1e9b2d460
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "b2f5d8a1c390"
down_revision = "a7c1e9b2d460"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("saved_views",
                    sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
                    sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
                    sa.Column("scope", sa.String(20), primary_key=True),
                    sa.Column("name", sa.String(60), primary_key=True),
                    sa.Column("state", postgresql.JSONB(), nullable=False))


def downgrade() -> None:
    op.drop_table("saved_views")
