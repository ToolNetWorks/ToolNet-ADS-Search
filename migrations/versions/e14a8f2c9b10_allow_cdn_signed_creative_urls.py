"""allow cdn_signed creative media urls

Revision ID: e14a8f2c9b10
Revises: c72a1fb32644
Create Date: 2026-12-03 03:12:00.000000

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e14a8f2c9b10"
down_revision: str | None = "c72a1fb32644"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Allow verified signed CDN media URLs while blocking unclassified temporary URLs."""
    op.drop_constraint(
        op.f("ck_creatives_valid_media_url_kind"),
        "creatives",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_creatives_no_temporary_media_url"),
        "creatives",
        type_="check",
    )
    op.alter_column(
        "creatives",
        "media_url",
        existing_type=sa.String(length=2048),
        type_=sa.String(length=4096),
        existing_nullable=True,
    )
    op.alter_column(
        "creatives",
        "thumbnail_url",
        existing_type=sa.String(length=2048),
        type_=sa.String(length=4096),
        existing_nullable=True,
    )
    op.create_check_constraint(
        op.f("ck_creatives_valid_media_url_kind"),
        "creatives",
        "media_url_kind IN ('public', 'cdn_signed', 'temporary', 'unknown')",
    )
    op.create_check_constraint(
        op.f("ck_creatives_no_temporary_media_url"),
        "creatives",
        "media_url_kind IN ('public', 'cdn_signed') OR media_url IS NULL",
    )


def downgrade() -> None:
    """Revert creatives URL length and check constraints cleanly."""
    op.execute(
        sa.text(
            "UPDATE creatives SET media_url = NULL, media_url_kind = 'temporary' "
            "WHERE media_url_kind = 'cdn_signed'"
        )
    )
    op.drop_constraint(
        op.f("ck_creatives_valid_media_url_kind"),
        "creatives",
        type_="check",
    )
    op.drop_constraint(
        op.f("ck_creatives_no_temporary_media_url"),
        "creatives",
        type_="check",
    )
    op.alter_column(
        "creatives",
        "thumbnail_url",
        existing_type=sa.String(length=4096),
        type_=sa.String(length=2048),
        existing_nullable=True,
    )
    op.alter_column(
        "creatives",
        "media_url",
        existing_type=sa.String(length=4096),
        type_=sa.String(length=2048),
        existing_nullable=True,
    )
    op.create_check_constraint(
        op.f("ck_creatives_valid_media_url_kind"),
        "creatives",
        "media_url_kind IN ('public', 'temporary', 'unknown')",
    )
    op.create_check_constraint(
        op.f("ck_creatives_no_temporary_media_url"),
        "creatives",
        "media_url_kind = 'public' OR media_url IS NULL",
    )
