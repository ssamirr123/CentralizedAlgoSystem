"""Stocks Research Engine: stock_scan_runs + stock_fundamentals

Revision ID: c9d0e1f2a3b4
Revises: a7b8c9d0e1f2
Create Date: 2026-12-02 12:00:00
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c9d0e1f2a3b4"
down_revision = "a7b8c9d0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "stock_scan_runs",
        sa.Column("scan_id", sa.String(length=36), primary_key=True),
        sa.Column("market", sa.String(length=8), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=True),
        sa.Column("progress_done", sa.Integer(), nullable=False),
        sa.Column("progress_total", sa.Integer(), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("funnel", sa.JSON(), nullable=True),
        sa.Column("results", sa.JSON(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("requested_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_stock_scan_runs_market", "stock_scan_runs", ["market"])
    op.create_index("ix_stock_scan_runs_status", "stock_scan_runs", ["status"])
    op.create_index("ix_stock_scan_runs_created_at", "stock_scan_runs", ["created_at"])

    op.create_table(
        "stock_fundamentals",
        sa.Column("yahoo_symbol", sa.String(length=32), primary_key=True),
        sa.Column("market", sa.String(length=8), nullable=False),
        sa.Column("raw", sa.JSON(), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_stock_fundamentals_market", "stock_fundamentals", ["market"])


def downgrade() -> None:
    op.drop_index("ix_stock_fundamentals_market", table_name="stock_fundamentals")
    op.drop_table("stock_fundamentals")
    op.drop_index("ix_stock_scan_runs_created_at", table_name="stock_scan_runs")
    op.drop_index("ix_stock_scan_runs_status", table_name="stock_scan_runs")
    op.drop_index("ix_stock_scan_runs_market", table_name="stock_scan_runs")
    op.drop_table("stock_scan_runs")
