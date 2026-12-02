"""add verified product evidence for discovery

Revision ID: 9e61a1f84c20
Revises: d4ca08fcb15b
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "9e61a1f84c20"
down_revision = "d4ca08fcb15b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "advertisement_product_evidence",
        sa.Column("advertisement_id", sa.Uuid(), nullable=False),
        sa.Column("source_provider", sa.String(length=64), nullable=False),
        sa.Column("product_key", sa.String(length=64), nullable=False),
        sa.Column("evidence_reference", sa.String(length=300), nullable=False),
        sa.Column("verification_status", sa.String(length=24), nullable=False),
        sa.Column("profile", sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"), nullable=False),
        sa.Column("algorithm_version", sa.String(length=64), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("verification_status IN ('verified', 'insufficient_data', 'revoked')", name=op.f("ck_advertisement_product_evidence_valid_product_evidence_status")),
        sa.CheckConstraint("length(product_key) = 64 AND length(evidence_reference) > 0", name=op.f("ck_advertisement_product_evidence_product_evidence_identity_format")),
        sa.ForeignKeyConstraint(["advertisement_id"], ["advertisements.id"], name=op.f("fk_advertisement_product_evidence_advertisement_id_advertisements"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_advertisement_product_evidence")),
        sa.UniqueConstraint("advertisement_id", "source_provider", name=op.f("uq_advertisement_product_evidence_ad_product_evidence_identity")),
    )
    op.create_index("ix_product_evidence_product_key", "advertisement_product_evidence", ["product_key", "source_provider"])
    op.create_index("ix_product_evidence_expiry", "advertisement_product_evidence", ["expires_at"], postgresql_where=sa.text("verification_status = 'verified'"))


def downgrade() -> None:
    op.drop_index("ix_product_evidence_expiry", table_name="advertisement_product_evidence", postgresql_where=sa.text("verification_status = 'verified'"))
    op.drop_index("ix_product_evidence_product_key", table_name="advertisement_product_evidence")
    op.drop_table("advertisement_product_evidence")
