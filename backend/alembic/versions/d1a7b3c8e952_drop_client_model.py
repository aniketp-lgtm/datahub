"""drop the client model

Revision ID: d1a7b3c8e952
Revises: c9f6a1d4e730
Create Date: 2026-12-23 18:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = 'd1a7b3c8e952'
down_revision: Union[str, None] = 'c9f6a1d4e730'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    for t in ("file_mappings", "column_aliases", "model_versions", "client_models"):
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
    op.execute("DELETE FROM notifications WHERE kind = 'mapping'")


def downgrade() -> None:
    raise NotImplementedError("The client model was removed for good; restore the database from a backup to get it back.")
