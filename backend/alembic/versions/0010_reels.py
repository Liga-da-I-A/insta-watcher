"""reels: video uploads and the fields of a reel

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-08 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Plain ADD COLUMN (see 0004): media_asset rows reference scheduled_post, so a batch that
    # recreates the table could fail on boot. Existing posts are photos: the defaults fit them.
    op.add_column(
        "scheduled_post",
        sa.Column("share_to_feed", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column("scheduled_post", sa.Column("thumb_offset_ms", sa.Integer(), nullable=True))
    op.add_column("scheduled_post", sa.Column("container_created_at", sa.String(27), nullable=True))
    op.add_column("media_asset", sa.Column("duration_ms", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("media_asset", "duration_ms")
    op.drop_column("scheduled_post", "container_created_at")
    op.drop_column("scheduled_post", "thumb_offset_ms")
    op.drop_column("scheduled_post", "share_to_feed")
