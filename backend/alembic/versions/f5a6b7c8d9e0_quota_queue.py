"""Coordinate provider budgets and persist waiting workflow deadlines.

Revision ID: f5a6b7c8d9e0
Revises: e4f5a6b7c8d9
"""

import sqlalchemy as sa
from alembic import op

revision = "f5a6b7c8d9e0"
down_revision = "e4f5a6b7c8d9"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "provider_quota",
        sa.Column("key", sa.String(255), primary_key=True),
        sa.Column("minute_tokens", sa.Float(), nullable=False),
        sa.Column("day_tokens", sa.Float(), nullable=False),
        sa.Column("minute_requests", sa.Float(), nullable=False),
        sa.Column("day_requests", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("blocked_until", sa.DateTime(timezone=True)),
    )
    op.add_column("analysis_runs", sa.Column("retry_at", sa.DateTime(timezone=True)))
    op.add_column("analysis_runs", sa.Column("deadline_at", sa.DateTime(timezone=True)))
    op.add_column(
        "analysis_runs",
        sa.Column(
            "automatic_retries", sa.Integer(), server_default="0", nullable=False
        ),
    )


def downgrade():
    for name in ("automatic_retries", "deadline_at", "retry_at"):
        op.drop_column("analysis_runs", name)
    op.drop_table("provider_quota")
