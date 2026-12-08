"""National day-ahead weather for weather feature sets

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "day_ahead_weather",
        sa.Column("valid_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("variable", sa.String(length=32), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("valid_at", "variable", name=op.f("pk_day_ahead_weather")),
    )


def downgrade() -> None:
    op.drop_table("day_ahead_weather")
