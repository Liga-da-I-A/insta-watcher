"""integrations: Apify and OpenRouter keys connected from the dashboard

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-15 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "integration",
        sa.Column("provider", sa.String(16), primary_key=True),
        sa.Column("secret_encrypted", sa.LargeBinary(), nullable=False),
        sa.Column("refresh_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("expires_at", sa.String(27), nullable=True),
        sa.Column("client_id", sa.String(128), nullable=True),
        sa.Column("method", sa.String(8), nullable=False),
        sa.Column("label", sa.String(128), nullable=True),
        sa.Column("connected_at", sa.String(27), nullable=False),
    )
    op.create_table(
        "oauth_client",
        sa.Column("provider", sa.String(16), primary_key=True),
        sa.Column("redirect_uri", sa.String(300), primary_key=True),
        sa.Column("client_id", sa.String(128), nullable=False),
        sa.Column("created_at", sa.String(27), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("oauth_client")
    op.drop_table("integration")
