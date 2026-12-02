"""add collector job lifecycle lease and retention indexes

Revision ID: baf8c366387c
Revises: dc37bcce0f99
Create Date: 2026-12-02 13:22:29.100717

"""
import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'baf8c366387c'
down_revision: str | None = 'dc37bcce0f99'
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_index('ix_advertisement_sources_retention_expires_at', 'advertisement_sources', ['retention_expires_at'], unique=False, postgresql_where=sa.text('retention_expires_at IS NOT NULL'))
    op.add_column('collector_jobs', sa.Column('worker_id', sa.String(length=128), nullable=True))
    op.add_column('collector_jobs', sa.Column('heartbeat_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('collector_jobs', sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('collector_jobs', sa.Column('deadline_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('collector_jobs', sa.Column('cursor_context', sa.Text(), nullable=True))
    op.add_column('collector_jobs', sa.Column('page_budget', sa.Integer(), server_default=sa.text('1'), nullable=False))
    op.create_check_constraint(op.f('ck_collector_jobs_page_budget_nonnegative'), 'collector_jobs', 'page_budget >= 0')
    op.create_check_constraint(op.f('ck_collector_jobs_lease_after_heartbeat'), 'collector_jobs', 'lease_expires_at IS NULL OR heartbeat_at IS NULL OR lease_expires_at >= heartbeat_at')
    op.create_index('ix_collector_jobs_completed_at', 'collector_jobs', ['completed_at'], unique=False, postgresql_where=sa.text('completed_at IS NOT NULL'))
    op.create_index('ix_collector_jobs_running_lease', 'collector_jobs', ['status', 'lease_expires_at'], unique=False, postgresql_where=sa.text("((status)::text = 'running'::text)"))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_collector_jobs_running_lease', table_name='collector_jobs', postgresql_where=sa.text("((status)::text = 'running'::text)"))
    op.drop_index('ix_collector_jobs_completed_at', table_name='collector_jobs', postgresql_where=sa.text('completed_at IS NOT NULL'))
    op.drop_constraint(op.f('ck_collector_jobs_lease_after_heartbeat'), 'collector_jobs', type_='check')
    op.drop_constraint(op.f('ck_collector_jobs_page_budget_nonnegative'), 'collector_jobs', type_='check')
    op.drop_column('collector_jobs', 'page_budget')
    op.drop_column('collector_jobs', 'cursor_context')
    op.drop_column('collector_jobs', 'deadline_at')
    op.drop_column('collector_jobs', 'lease_expires_at')
    op.drop_column('collector_jobs', 'heartbeat_at')
    op.drop_column('collector_jobs', 'worker_id')
    op.drop_index('ix_advertisement_sources_retention_expires_at', table_name='advertisement_sources', postgresql_where=sa.text('retention_expires_at IS NOT NULL'))
