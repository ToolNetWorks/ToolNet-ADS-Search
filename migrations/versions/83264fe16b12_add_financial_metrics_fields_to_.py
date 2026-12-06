"""add_financial_metrics_fields_to_advertisements

Revision ID: 83264fe16b12
Revises: c3e8f1a4b902
Create Date: 2026-12-06 08:03:15.787100

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import NUMERIC

# revision identifiers, used by Alembic.
revision: str = '83264fe16b12'
down_revision: str | None = 'c3e8f1a4b902'
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('advertisements', sa.Column('budget', sa.BigInteger(), nullable=True))
    op.add_column('advertisements', sa.Column('daily_budget', sa.BigInteger(), nullable=True))
    op.add_column('advertisements', sa.Column('lifetime_budget', sa.BigInteger(), nullable=True))
    op.add_column('advertisements', sa.Column('budget_currency', sa.String(length=3), nullable=True))
    op.add_column('advertisements', sa.Column('current_week_spend', sa.BigInteger(), nullable=True))
    op.add_column('advertisements', sa.Column('spend_scope', sa.String(length=32), nullable=True))
    op.add_column('advertisements', sa.Column('measurement_period', sa.String(length=64), nullable=True))
    op.add_column('advertisements', sa.Column('video_views', sa.BigInteger(), nullable=True))
    op.add_column('advertisements', sa.Column('reaction_count', sa.BigInteger(), nullable=True))
    op.add_column('advertisements', sa.Column('clicks', sa.BigInteger(), nullable=True))
    op.add_column('advertisements', sa.Column('cpm', NUMERIC(10, 4), nullable=True))
    op.add_column('advertisements', sa.Column('cpc', NUMERIC(10, 4), nullable=True))
    op.add_column('advertisements', sa.Column('ctr', NUMERIC(10, 4), nullable=True))
    op.add_column('advertisements', sa.Column('frequency', NUMERIC(10, 4), nullable=True))
    op.add_column('advertisements', sa.Column('ad_delivery_start_time', sa.DateTime(timezone=True), nullable=True))
    op.add_column('advertisements', sa.Column('ad_delivery_stop_time', sa.DateTime(timezone=True), nullable=True))
    op.add_column('advertisements', sa.Column('paid_impressions', sa.BigInteger(), nullable=True))
    op.add_column('advertisements', sa.Column('global_reach', sa.BigInteger(), nullable=True))
    op.add_column('advertisements', sa.Column('vn_reach', sa.BigInteger(), nullable=True))

    # Check constraints
    op.create_check_constraint('budget_nonnegative', 'advertisements', 'budget IS NULL OR budget >= 0')
    op.create_check_constraint('daily_budget_nonnegative', 'advertisements', 'daily_budget IS NULL OR daily_budget >= 0')
    op.create_check_constraint('lifetime_budget_nonnegative', 'advertisements', 'lifetime_budget IS NULL OR lifetime_budget >= 0')
    op.create_check_constraint('current_week_spend_nonnegative', 'advertisements', 'current_week_spend IS NULL OR current_week_spend >= 0')
    op.create_check_constraint('video_views_nonnegative', 'advertisements', 'video_views IS NULL OR video_views >= 0')
    op.create_check_constraint('reaction_count_nonnegative', 'advertisements', 'reaction_count IS NULL OR reaction_count >= 0')
    op.create_check_constraint('clicks_nonnegative', 'advertisements', 'clicks IS NULL OR clicks >= 0')
    op.create_check_constraint('cpm_nonnegative', 'advertisements', 'cpm IS NULL OR cpm >= 0')
    op.create_check_constraint('cpc_nonnegative', 'advertisements', 'cpc IS NULL OR cpc >= 0')
    op.create_check_constraint('ctr_range', 'advertisements', 'ctr IS NULL OR (ctr >= 0 AND ctr <= 1)')
    op.create_check_constraint('frequency_nonnegative', 'advertisements', 'frequency IS NULL OR frequency >= 0')
    op.create_check_constraint('paid_impressions_nonnegative', 'advertisements', 'paid_impressions IS NULL OR paid_impressions >= 0')
    op.create_check_constraint('global_reach_nonnegative', 'advertisements', 'global_reach IS NULL OR global_reach >= 0')
    op.create_check_constraint('vn_reach_nonnegative', 'advertisements', 'vn_reach IS NULL OR vn_reach >= 0')
    op.create_check_constraint('budget_currency_format', 'advertisements', "budget_currency IS NULL OR (length(budget_currency) = 3 AND budget_currency = upper(budget_currency))")
    op.create_check_constraint('ad_delivery_time_order', 'advertisements', 'ad_delivery_start_time IS NULL OR ad_delivery_stop_time IS NULL OR ad_delivery_stop_time >= ad_delivery_start_time')


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('ad_delivery_time_order', 'advertisements', type_='check')
    op.drop_constraint('budget_currency_format', 'advertisements', type_='check')
    op.drop_constraint('vn_reach_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('global_reach_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('paid_impressions_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('frequency_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('ctr_range', 'advertisements', type_='check')
    op.drop_constraint('cpc_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('cpm_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('clicks_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('reaction_count_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('video_views_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('current_week_spend_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('lifetime_budget_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('daily_budget_nonnegative', 'advertisements', type_='check')
    op.drop_constraint('budget_nonnegative', 'advertisements', type_='check')

    op.drop_column('advertisements', 'vn_reach')
    op.drop_column('advertisements', 'global_reach')
    op.drop_column('advertisements', 'paid_impressions')
    op.drop_column('advertisements', 'ad_delivery_stop_time')
    op.drop_column('advertisements', 'ad_delivery_start_time')
    op.drop_column('advertisements', 'frequency')
    op.drop_column('advertisements', 'ctr')
    op.drop_column('advertisements', 'cpc')
    op.drop_column('advertisements', 'cpm')
    op.drop_column('advertisements', 'clicks')
    op.drop_column('advertisements', 'reaction_count')
    op.drop_column('advertisements', 'video_views')
    op.drop_column('advertisements', 'measurement_period')
    op.drop_column('advertisements', 'spend_scope')
    op.drop_column('advertisements', 'current_week_spend')
    op.drop_column('advertisements', 'budget_currency')
    op.drop_column('advertisements', 'lifetime_budget')
    op.drop_column('advertisements', 'daily_budget')
    op.drop_column('advertisements', 'budget')