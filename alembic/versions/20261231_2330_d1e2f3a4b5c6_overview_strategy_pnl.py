"""TCC Overview: strategy_daily_pnl + algo_pnl_snapshots

Revision ID: d1e2f3a4b5c6
Revises: c9d0e1f2a3b4
Create Date: 2026-12-31 23:30:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d1e2f3a4b5c6"
down_revision = "c9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "strategy_daily_pnl",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("algo_id", sa.Integer(), sa.ForeignKey("algos.id"), nullable=False),
        sa.Column("server_id", sa.Integer(), sa.ForeignKey("servers.id"), nullable=False),
        sa.Column("strategy", sa.String(length=60), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("realised", sa.Float(), nullable=False),
        sa.Column("open_mtm", sa.Float(), nullable=True),
        sa.Column("open_legs", sa.Integer(), nullable=False),
        sa.Column("trades", sa.Integer(), nullable=False),
        sa.Column("last_entry", sa.String(length=19), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("algo_id", "server_id", "strategy", "date", name="uq_strategy_daily_pnl"),
    )
    op.create_index("ix_strategy_daily_pnl_id", "strategy_daily_pnl", ["id"])
    op.create_index("ix_strategy_daily_pnl_algo_id", "strategy_daily_pnl", ["algo_id"])
    op.create_index("ix_strategy_daily_pnl_server_id", "strategy_daily_pnl", ["server_id"])
    op.create_index("ix_strategy_daily_pnl_date", "strategy_daily_pnl", ["date"])
    op.create_table(
        "algo_pnl_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("algo_id", sa.Integer(), sa.ForeignKey("algos.id"), nullable=False),
        sa.Column("server_id", sa.Integer(), sa.ForeignKey("servers.id"), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("realised", sa.Float(), nullable=False),
        sa.Column("open_mtm", sa.Float(), nullable=False),
        sa.Column("extra", sa.JSON(), nullable=True),
    )
    op.create_index("ix_algo_pnl_snapshots_id", "algo_pnl_snapshots", ["id"])
    op.create_index("ix_algo_pnl_snapshots_algo_id", "algo_pnl_snapshots", ["algo_id"])
    op.create_index("ix_algo_pnl_snapshots_server_id", "algo_pnl_snapshots", ["server_id"])
    op.create_index("ix_algo_pnl_snapshots_timestamp", "algo_pnl_snapshots", ["timestamp"])
    op.create_index("ix_algo_pnl_snapshots_date", "algo_pnl_snapshots", ["date"])


def downgrade() -> None:
    op.drop_table("algo_pnl_snapshots")
    op.drop_table("strategy_daily_pnl")
