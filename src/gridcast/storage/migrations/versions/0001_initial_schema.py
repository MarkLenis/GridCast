"""Initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "forecast_scores",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("target_day", sa.Date(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("intervals", sa.Integer(), nullable=False),
        sa.Column("mae", sa.Float(), nullable=False),
        sa.Column("rmse", sa.Float(), nullable=False),
        sa.Column("pinball", sa.Float(), nullable=True),
        sa.Column("coverage", sa.Float(), nullable=True),
        sa.Column(
            "computed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecast_scores")),
        sa.UniqueConstraint(
            "target_day", "source", "model_version", name=op.f("uq_forecast_scores_target_day")
        ),
    )
    op.create_table(
        "forecasts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("model_version", sa.String(length=64), nullable=False),
        sa.Column("target_day", sa.Date(), nullable=False),
        sa.Column("interval_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("p10", sa.Float(), nullable=False),
        sa.Column("p50", sa.Float(), nullable=False),
        sa.Column("p90", sa.Float(), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data_cutoff", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "p10 <= p50 AND p50 <= p90", name=op.f("ck_forecasts_ordered_quantiles")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forecasts")),
        sa.UniqueConstraint(
            "source", "model_version", "interval_start", name=op.f("uq_forecasts_source")
        ),
    )
    op.create_index(
        op.f("ix_forecasts_target_day"),
        "forecasts",
        ["target_day", "source", "model_version"],
        unique=False,
    )
    op.create_table(
        "grid_load",
        sa.Column("interval_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("load_mw", sa.Float(), nullable=True),
        sa.Column("day_ahead_p10", sa.Float(), nullable=True),
        sa.Column("day_ahead_p50", sa.Float(), nullable=True),
        sa.Column("day_ahead_p90", sa.Float(), nullable=True),
        sa.Column("week_ahead_p50", sa.Float(), nullable=True),
        sa.Column("most_recent_p10", sa.Float(), nullable=True),
        sa.Column("most_recent_p50", sa.Float(), nullable=True),
        sa.Column("most_recent_p90", sa.Float(), nullable=True),
        sa.Column("dataset", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("interval_start", name=op.f("pk_grid_load")),
    )
    op.create_table(
        "pipeline_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("command", sa.String(length=32), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("target_day", sa.Date(), nullable=True),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("run_url", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pipeline_runs")),
    )
    op.create_index(
        op.f("ix_pipeline_runs_command"), "pipeline_runs", ["command", "started_at"], unique=False
    )
    op.create_table(
        "weather_forecasts",
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("valid_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("variable", sa.String(length=64), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint(
            "issued_on", "valid_at", "variable", name=op.f("pk_weather_forecasts")
        ),
    )


def downgrade() -> None:
    op.drop_table("weather_forecasts")
    op.drop_index(op.f("ix_pipeline_runs_command"), table_name="pipeline_runs")
    op.drop_table("pipeline_runs")
    op.drop_table("grid_load")
    op.drop_index(op.f("ix_forecasts_target_day"), table_name="forecasts")
    op.drop_table("forecasts")
    op.drop_table("forecast_scores")
