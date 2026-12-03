"""Configure FREE searches per subscription cycle, preserving usage history."""

import sqlalchemy as sa
from alembic import op

revision = "a81c6279de30"
down_revision = "f2a9c4e1b803"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("subscription_plans", sa.Column("cycle_search_limit", sa.Integer(), nullable=True))
    op.execute(
        "UPDATE subscription_plans SET cycle_search_limit=100, billing_cycle_days=30, "
        "daily_search_limit=NULL WHERE plan_code='free'"
    )


def downgrade() -> None:
    op.execute("UPDATE subscription_plans SET daily_search_limit=10 WHERE plan_code='free' AND daily_search_limit IS NULL")
    op.drop_column("subscription_plans", "cycle_search_limit")
