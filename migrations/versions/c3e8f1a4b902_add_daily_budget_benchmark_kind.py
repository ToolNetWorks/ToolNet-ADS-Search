"""add daily_budget benchmark kind to benchmark_records

Revision ID: c3e8f1a4b902
Revises: a81c6279de30
Create Date: 2026-12-03 20:46:00.000000

"""
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3e8f1a4b902"
down_revision: str | None = "a81c6279de30"
branch_labels: str | None = None
depends_on: str | None = None

_NEW_CONSTRAINT = (
    "kind IN ('daily_budget', 'cpm', 'frequency', 'ctr', "
    "'conversation_rate', 'cpc', 'cost_per_conversation')"
)
_OLD_CONSTRAINT = (
    "kind IN ('cpm', 'frequency', 'ctr', 'conversation_rate', "
    "'cpc', 'cost_per_conversation')"
)


def upgrade() -> None:
    """Allow calibrated daily_budget benchmarks in benchmark_records."""
    op.drop_constraint(
        op.f("ck_benchmark_records_valid_benchmark_kind"),
        "benchmark_records",
        type_="check",
    )
    op.create_check_constraint(
        "valid_benchmark_kind",
        "benchmark_records",
        _NEW_CONSTRAINT,
    )


def downgrade() -> None:
    """Revert valid_benchmark_kind check constraint to pre-V3 kinds."""
    op.drop_constraint(
        op.f("ck_benchmark_records_valid_benchmark_kind"),
        "benchmark_records",
        type_="check",
    )
    op.create_check_constraint(
        "valid_benchmark_kind",
        "benchmark_records",
        _OLD_CONSTRAINT,
    )
