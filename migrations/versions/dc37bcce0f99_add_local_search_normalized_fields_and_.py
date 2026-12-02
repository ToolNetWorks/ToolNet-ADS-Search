"""add local search normalized fields and indexes

Revision ID: dc37bcce0f99
Revises: 188e470f575e
Create Date: 2026-12-02 09:51:47.186120

"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.app.utils.text_normalization import normalize_optional_search_text

# revision identifiers, used by Alembic.
revision: str = 'dc37bcce0f99'
down_revision: str | None = '188e470f575e'
branch_labels: str | None = None
depends_on: str | None = None


def _backfill_normalized_search_fields() -> None:
    bind = op.get_bind()

    ad_rows = bind.execute(
        sa.text(
            "SELECT id, title, body, description "
            "FROM advertisements "
            "WHERE title IS NOT NULL OR body IS NOT NULL OR description IS NOT NULL"
        )
    ).mappings()
    ad_updates = [
        {
            "id": row["id"],
            "title_normalized": normalize_optional_search_text(row["title"]),
            "body_normalized": normalize_optional_search_text(row["body"]),
            "description_normalized": normalize_optional_search_text(
                row["description"]
            ),
        }
        for row in ad_rows
    ]
    if ad_updates:
        bind.execute(
            sa.text(
                "UPDATE advertisements SET "
                "title_normalized = :title_normalized, "
                "body_normalized = :body_normalized, "
                "description_normalized = :description_normalized "
                "WHERE id = :id"
            ),
            ad_updates,
        )

    page_rows = bind.execute(
        sa.text("SELECT id, page_name FROM fanpages WHERE page_name IS NOT NULL")
    ).mappings()
    page_updates = [
        {
            "id": row["id"],
            "page_name_normalized": normalize_optional_search_text(row["page_name"]),
        }
        for row in page_rows
    ]
    if page_updates:
        bind.execute(
            sa.text(
                "UPDATE fanpages SET page_name_normalized = :page_name_normalized "
                "WHERE id = :id"
            ),
            page_updates,
        )


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.add_column('advertisements', sa.Column('title_normalized', sa.Text(), nullable=True))
    op.add_column('advertisements', sa.Column('body_normalized', sa.Text(), nullable=True))
    op.add_column('advertisements', sa.Column('description_normalized', sa.Text(), nullable=True))
    op.add_column(
        'advertisements',
        sa.Column(
            'search_vector',
            postgresql.TSVECTOR(),
            sa.Computed(
                "(setweight(to_tsvector('simple'::regconfig, COALESCE(title_normalized, ''::text)), 'A'::\"char\") "
                "|| setweight(to_tsvector('simple'::regconfig, COALESCE(body_normalized, ''::text)), 'B'::\"char\")) "
                "|| setweight(to_tsvector('simple'::regconfig, COALESCE(description_normalized, ''::text)), 'C'::\"char\")",
                persisted=True,
            ),
            nullable=True,
        ),
    )
    op.add_column('fanpages', sa.Column('page_name_normalized', sa.Text(), nullable=True))

    _backfill_normalized_search_fields()

    op.create_index('ix_advertisements_first_seen_at', 'advertisements', [sa.literal_column('first_seen_at DESC')], unique=False)
    op.create_index('ix_advertisements_library_id', 'advertisements', ['library_id'], unique=False)
    op.create_index('ix_advertisements_page_id', 'advertisements', ['page_id'], unique=False, postgresql_where=sa.text('page_id IS NOT NULL'))
    op.create_index('ix_advertisements_publisher_platforms', 'advertisements', ['publisher_platforms'], unique=False, postgresql_using='gin')
    op.create_index('ix_advertisements_search_vector', 'advertisements', ['search_vector'], unique=False, postgresql_using='gin')
    op.create_index('ix_advertisements_title_norm_trgm', 'advertisements', ['title_normalized'], unique=False, postgresql_using='gin', postgresql_ops={'title_normalized': 'gin_trgm_ops'}, postgresql_where=sa.text('title_normalized IS NOT NULL'))
    op.create_index('ix_domains_verified_registrable_trgm', 'domains', ['registrable_domain'], unique=False, postgresql_using='gin', postgresql_ops={'registrable_domain': 'gin_trgm_ops'}, postgresql_where=sa.text("((verification_status)::text = 'verified'::text)"))
    op.create_index('ix_fanpages_page_name_fts', 'fanpages', [sa.literal_column("to_tsvector('simple'::regconfig, COALESCE(page_name_normalized, ''::text))")], unique=False, postgresql_using='gin')
    op.create_index('ix_fanpages_page_name_trgm', 'fanpages', ['page_name_normalized'], unique=False, postgresql_using='gin', postgresql_ops={'page_name_normalized': 'gin_trgm_ops'}, postgresql_where=sa.text('page_name_normalized IS NOT NULL'))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_fanpages_page_name_trgm', table_name='fanpages', postgresql_using='gin', postgresql_ops={'page_name_normalized': 'gin_trgm_ops'}, postgresql_where=sa.text('page_name_normalized IS NOT NULL'))
    op.drop_index('ix_fanpages_page_name_fts', table_name='fanpages', postgresql_using='gin')
    op.drop_column('fanpages', 'page_name_normalized')
    op.drop_index('ix_domains_verified_registrable_trgm', table_name='domains', postgresql_using='gin', postgresql_ops={'registrable_domain': 'gin_trgm_ops'}, postgresql_where=sa.text("((verification_status)::text = 'verified'::text)"))
    op.drop_index('ix_advertisements_title_norm_trgm', table_name='advertisements', postgresql_using='gin', postgresql_ops={'title_normalized': 'gin_trgm_ops'}, postgresql_where=sa.text('title_normalized IS NOT NULL'))
    op.drop_index('ix_advertisements_search_vector', table_name='advertisements', postgresql_using='gin')
    op.drop_index('ix_advertisements_publisher_platforms', table_name='advertisements', postgresql_using='gin')
    op.drop_index('ix_advertisements_page_id', table_name='advertisements', postgresql_where=sa.text('page_id IS NOT NULL'))
    op.drop_index('ix_advertisements_library_id', table_name='advertisements')
    op.drop_index('ix_advertisements_first_seen_at', table_name='advertisements')
    op.drop_column('advertisements', 'search_vector')
    op.drop_column('advertisements', 'description_normalized')
    op.drop_column('advertisements', 'body_normalized')
    op.drop_column('advertisements', 'title_normalized')
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")
