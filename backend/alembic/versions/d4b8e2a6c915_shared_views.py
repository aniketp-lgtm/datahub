"""shared views and views over several projects

Revision ID: d4b8e2a6c915
Revises: c3a9e1f7b204
"""
import sqlalchemy as sa
from alembic import op

revision = "d4b8e2a6c915"
down_revision = "c3a9e1f7b204"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("saved_views", sa.Column("projects_key", sa.String(length=4000), server_default="", nullable=False))
    op.add_column("saved_views", sa.Column("shared", sa.Boolean(), server_default=sa.text("false"), nullable=False))
    op.drop_constraint("saved_views_pkey", "saved_views", type_="primary")
    op.create_primary_key("saved_views_pkey", "saved_views", ["user_id", "project_id", "scope", "name", "projects_key"])


def downgrade() -> None:
    op.execute("delete from saved_views where projects_key <> '' or name = ''")
    op.drop_constraint("saved_views_pkey", "saved_views", type_="primary")
    op.create_primary_key("saved_views_pkey", "saved_views", ["user_id", "project_id", "scope", "name"])
    op.drop_column("saved_views", "shared")
    op.drop_column("saved_views", "projects_key")
