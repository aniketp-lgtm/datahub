"""comments, cell history, snapshots and saved charts for linked sheets

Revision ID: c3a9e1f7b204
Revises: b2f5d8a1c390
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c3a9e1f7b204"
down_revision = "b2f5d8a1c390"
branch_labels = None
depends_on = None

TABLES = ("sheet_comments", "sheet_cell_changes", "sheet_snapshots", "sheet_views")


def _file():
    return [sa.Column("file_id", sa.UUID(), sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("at", sa.DateTime(timezone=True), nullable=False)]


def _cell():
    return [sa.Column("tab", sa.String(200), nullable=False), sa.Column("row", sa.Integer(), nullable=False),
            sa.Column("col", sa.Integer(), nullable=False)]


def upgrade() -> None:
    op.create_table("sheet_comments", sa.Column("id", sa.UUID(), primary_key=True), *_file(), *_cell(),
                    sa.Column("value", sa.Text(), nullable=False), sa.Column("text", sa.Text(), nullable=False),
                    sa.Column("resolved_at", sa.DateTime(timezone=True)))
    op.create_table("sheet_cell_changes", sa.Column("id", sa.BigInteger(), primary_key=True), *_file(), *_cell(),
                    sa.Column("old", sa.Text(), nullable=False), sa.Column("new", sa.Text(), nullable=False))
    op.create_table("sheet_snapshots", sa.Column("id", sa.BigInteger(), primary_key=True), *_file(),
                    sa.Column("why", sa.String(100), nullable=False), sa.Column("data", sa.LargeBinary(), nullable=False),
                    sa.Column("cells", sa.Integer(), nullable=False))
    op.create_table("sheet_views", sa.Column("id", sa.UUID(), primary_key=True), *_file(),
                    sa.Column("title", sa.String(100), nullable=False), sa.Column("tab", sa.String(200), nullable=False),
                    sa.Column("config", postgresql.JSONB()))
    for t in TABLES:
        op.create_index(f"ix_{t}_file_id", t, ["file_id"])


def downgrade() -> None:
    for t in TABLES:
        op.drop_table(t)
