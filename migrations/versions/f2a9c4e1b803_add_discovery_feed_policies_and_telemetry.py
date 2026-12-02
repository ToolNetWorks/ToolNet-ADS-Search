"""add discovery feed policies and telemetry

Revision ID: f2a9c4e1b803
Revises: e14a8f2c9b10
Create Date: 2026-12-03 03:55:00.000000

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f2a9c4e1b803"
down_revision: str | None = "e14a8f2c9b10"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add Discovery Feed configuration defaults and daily aggregate telemetry table."""
    op.add_column(
        "admin_policy_settings",
        sa.Column(
            "discovery_feed_page_size",
            sa.Integer(),
            server_default=sa.text("20"),
            nullable=False,
        ),
    )
    op.add_column(
        "admin_policy_settings",
        sa.Column(
            "discovery_prioritize_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.add_column(
        "admin_policy_settings",
        sa.Column(
            "discovery_prioritize_media",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.add_column(
        "admin_policy_settings",
        sa.Column(
            "discovery_prioritize_recent",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.add_column(
        "admin_policy_settings",
        sa.Column(
            "discovery_prioritize_scored",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.add_column(
        "admin_policy_settings",
        sa.Column(
            "discovery_diversity_enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_admin_policy_settings_valid_discovery_feed_page_size"),
        "admin_policy_settings",
        "discovery_feed_page_size >= 5 AND discovery_feed_page_size <= 50",
    )

    op.create_table(
        "discovery_telemetry_daily",
        sa.Column("telemetry_day_utc", sa.Date(), nullable=False),
        sa.Column(
            "discovery_feed_serves",
            sa.BigInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "local_search_served",
            sa.BigInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "gateway_search_served",
            sa.BigInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "discovery_feed_serves >= 0",
            name=op.f("ck_discovery_telemetry_daily_nonneg_discovery_feed_serves"),
        ),
        sa.CheckConstraint(
            "local_search_served >= 0",
            name=op.f("ck_discovery_telemetry_daily_nonneg_local_search_served"),
        ),
        sa.CheckConstraint(
            "gateway_search_served >= 0",
            name=op.f("ck_discovery_telemetry_daily_nonneg_gateway_search_served"),
        ),
        sa.PrimaryKeyConstraint(
            "telemetry_day_utc", name=op.f("pk_discovery_telemetry_daily")
        ),
    )


def downgrade() -> None:
    """Remove Discovery Feed telemetry table and policy columns cleanly."""
    op.drop_table("discovery_telemetry_daily")
    op.drop_constraint(
        op.f("ck_admin_policy_settings_valid_discovery_feed_page_size"),
        "admin_policy_settings",
        type_="check",
    )
    op.drop_column("admin_policy_settings", "discovery_diversity_enabled")
    op.drop_column("admin_policy_settings", "discovery_prioritize_scored")
    op.drop_column("admin_policy_settings", "discovery_prioritize_recent")
    op.drop_column("admin_policy_settings", "discovery_prioritize_media")
    op.drop_column("admin_policy_settings", "discovery_prioritize_active")
    op.drop_column("admin_policy_settings", "discovery_feed_page_size")
