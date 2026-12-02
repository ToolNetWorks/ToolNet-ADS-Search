# TASK 06.1 — Database Foundation

Updated: 2026-12-02 (UTC+7)<br>
Scope: database models, repository foundation, PostgreSQL schema and Alembic migration. Collector execution, local-first search orchestration and other TASK 06.2 work are not included.

## Architecture

- ToolNet ADS Search uses its own Neon PostgreSQL database, `toolnet-ads-search`; it does not share the ADS API database.
- SQLAlchemy 2 async models and session-scoped repositories define persistence. Repositories flush but do not commit; `session_transaction()` owns the transaction and rolls back the complete operation on failure.
- UUID primary keys, UTC-aware timestamps, database constraints, provenance and idempotency fields form the persistence foundation. JSON metadata is filtered to approved keys. Temporary/signed media URLs are not persisted as public media links.
- Alembic owns schema lifecycle. Migration target validation requires the dedicated database and direct Neon endpoint; an unversioned target must be empty. The read-only preflight transaction is completed before Alembic starts its migration transaction.
- No search/collector/provider/AI service was run to seed or populate the database.

## Tables and relationships

| Table | Purpose |
|---|---|
| `advertisements` | Canonical ad identity (`platform`, `library_id`), content and source dates/status, platform/country/language metadata, and first/last seen. |
| `fanpages` | Page identity and observed public page metadata. |
| `creatives` | Creative/media metadata, dimensions/duration, SHA-256 and perceptual fingerprints; temporary media URLs are rejected. |
| `domains` | Hostname and registrable-domain records with verification status/evidence. |
| `advertisement_domains` | Many-to-many ad/domain association; only verified product domains can be associated. |
| `advertisement_observations` | Timestamped source observations, status/date/impression snapshots and fingerprints. |
| `advertisement_sources` | Provider/operation/query provenance, permission metadata, retention policy and optional batch reference. |
| `collector_jobs` | Idempotent collector job lifecycle, counts and error code. |
| `ingestion_batches` | Per-job/provider batch lifecycle, counts and idempotency key. |

Relationships and delete behavior:

- An ad optionally references a fanpage by `(platform, page_id)`; deletion is restricted while referenced.
- An ad has many creatives, observations and source records; deleting the ad cascades to these records.
- Domains and ads are many-to-many through `advertisement_domains`. The association's composite foreign key requires a verified domain; deleting an in-use domain is restricted.
- A collector job has many ingestion batches; deleting the job cascades to batches. A batch may be referenced by multiple source records; deleting a batch sets those optional references to null.
- Unique keys enforce platform/library ID, platform/page ID, hostnames, provider creative identity, observation fingerprint, source identity, and job/batch idempotency.

## Indexes and constraints

The PostgreSQL catalog after migration contains 36 indexes total (35 application-table indexes plus Alembic's version-table primary-key index) and 82 constraints (81 application constraints plus that primary key). Primary/unique indexes are included in those totals.

Application indexes, by table:

- `advertisements`: `ix_advertisements_platform_page_id`, `ix_advertisements_status_last_seen_at`, `ix_advertisements_start_date` (partial: `start_date IS NOT NULL`), `ix_advertisements_last_seen_at` (descending), and `ix_advertisements_search_text_fts` (GIN); unique `(platform, library_id)`.
- `fanpages`: unique `(platform, page_id)`.
- `creatives`: `ix_creatives_advertisement_id`, `ix_creatives_sha256` (partial: `sha256 IS NOT NULL`); unique `(advertisement_id, source_provider, provider_creative_id)`.
- `domains`: `ix_domains_verified_registrable_domain`; unique hostname and `(id, verification_status)`.
- `advertisement_domains`: `ix_advertisement_domains_domain_id`; unique `(advertisement_id, domain_id)`.
- `advertisement_observations`: indexes on `advertisement_id`, `observed_at`, and `(provider, observed_at)`; unique `(advertisement_id, provider, observation_fingerprint)`.
- `advertisement_sources`: indexes on `provider` and `ingestion_batch_id`; unique `(advertisement_id, provider)`.
- `collector_jobs`: indexes on `(status, started_at)` and `provider`; unique `idempotency_key`.
- `ingestion_batches`: index on `(provider, status)`; unique `(collector_job_id, idempotency_key)`.

The FTS index expression is the same in SQLAlchemy metadata and the migration:

```sql
to_tsvector('simple'::regconfig, (((COALESCE(title, ''::character varying)::text || ' '::text) || COALESCE(body, ''::text)) || ' '::text) || COALESCE(description, ''::text))
```

It is a PostgreSQL GIN expression index using the default `tsvector_ops` operator class, with no predicate. Alembic compares it normally; index comparison is not disabled or excluded. The selected `simple` text configuration is available on PostgreSQL 17. It tokenizes words but does not provide Vietnamese stemming or accent folding. `pg_trgm` and `unaccent` were available locally but were not installed/enabled; no Vietnamese text-search configuration was present. These are search-quality limitations, not migration blockers.

Check constraints enforce valid lifecycle/status values, nonnegative counters and impressions, date ordering, canonical hash formats, retention expiry requirements, verified-domain evidence and media URL/type rules. Foreign keys enforce the relationships above.

## Connection and migration configuration

- `SEARCH_DATABASE_URL` is the Neon pooled endpoint used by application sessions; `SEARCH_DIRECT_DATABASE_URL` is the matching non-pooled endpoint for Alembic. Settings validate that both identify the same Neon project, database and credentials, require TLS, and reject a database other than `toolnet-ads-search`.
- Application defaults: pool size 3, max overflow 2, pool timeout 15 seconds, recycle 300 seconds, query timeout 30 seconds, pre-ping enabled. AsyncPG prepared-statement caches are disabled for Neon; connection parameters are hidden from SQL logs.
- Alembic uses the direct endpoint with `NullPool`, TLS and no prepared-statement cache. It refuses an unverified database identity, read-only server, unsupported PostgreSQL version or nonempty first-migration schema.
- Migration revision: **`188e470f575e`** (`initial ADS Search schema`, root revision).

## PostgreSQL local verification

Verified against the existing isolated local PostgreSQL **17.12** test database. Its application tables had no retained ad/page/creative records before the migration cycle.

- Downgrade to `base`, then `alembic upgrade head`: passed on the temporary local test database only.
- `alembic current`: `188e470f575e (head)`.
- `alembic check`: **No new upgrade operations detected**; FTS index participates in comparison.
- Catalog inspection confirmed all nine application tables, expected constraints/indexes, a valid GIN FTS index with `tsvector_ops`, and both partial predicates.
- The PostgreSQL integration test inserted and rolled back a local fixture, searched “trâu gác bếp” through the indexed `to_tsvector` expression, and confirmed the query plan can use `ix_advertisements_search_text_fts`.
- Database foundation and PostgreSQL repository/integration tests: **57 passed**.

## Neon verification

- Both pooled and direct connections succeeded with read-only identity/catalog probes. Each reported the exact `toolnet-ads-search` database on PostgreSQL 17; the schema was initially empty and had no migration history. The endpoints were validated as the matching pooled/direct pair. No ADS API database was targeted.
- `alembic upgrade head` ran through the direct endpoint. `alembic current` reported **`188e470f575e (head)`** and `alembic check` reported **No new upgrade operations detected**.
- Post-migration catalog inspection found the nine application tables, 82 constraints and 36 indexes, including the GIN expression index and partial indexes.
- No ADS/sample/test rows were created on Neon. The migration created schema only.

## Final verification and remaining limits

- Database-focused pytest: **57 passed**. The final full-suite run reported **658 passed, 0 skipped** in 38.63 seconds, with one existing Starlette `TestClient` deprecation warning. Scoped Ruff passed; Mypy passed for 24 source files. `git diff --cached --check` and `git diff --check` passed. Staged secret scan reported **0 findings across 33 files**; no environment file, database dump or test runtime artifact was staged.
- The schema/repositories do not implement the collector lifecycle, retention execution, local-first query policy, full Vietnamese normalization/ranking, tenant/auth controls, or production workload/performance validation. These remain outside this foundation scope; TASK 06 overall stays **IN PROGRESS** and TASK 06.2 is not started.
- FTS verification proves the chosen expression can find local test text and can use its GIN index; it is not a claim of full Vietnamese search quality or production-scale performance.
