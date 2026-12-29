"""Projects can be moved to the trash, and pinned.

Revision ID: a7c1e9b2d460
Revises: f4d0e6a8b395
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a7c1e9b2d460"
down_revision = "f4d0e6a8b395"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("projects", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("projects", sa.Column("deleted_by", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_projects_deleted_by", "projects", "users", ["deleted_by"], ["id"], ondelete="SET NULL")
    op.drop_constraint("uq_projects_group_name", "projects", type_="unique")
    op.create_index("uq_projects_group_name", "projects", ["group_id", "name"], unique=True,
                    postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_table("project_pins",
                    sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
                    sa.Column("project_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True))


def downgrade() -> None:
    op.drop_table("project_pins")
    op.drop_index("uq_projects_group_name", table_name="projects")
    op.create_unique_constraint("uq_projects_group_name", "projects", ["group_id", "name"])
    op.drop_constraint("fk_projects_deleted_by", "projects", type_="foreignkey")
    op.drop_column("projects", "deleted_by")
    op.drop_column("projects", "deleted_at")
