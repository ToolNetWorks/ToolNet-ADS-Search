from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import Domain
from backend.app.models.domain import advertisement_domains
from backend.app.repositories.base import BaseRepository


@dataclass(frozen=True)
class DomainUpsert:
    """Validated domain payload for atomic bulk repository upserts."""

    hostname: str
    registrable_domain: str
    verification_status: str
    verification_provider: str | None
    verification_reference: str | None
    observed_at: datetime
    allow_last_seen_advance: bool = True


class DomainRepository(BaseRepository[Domain]):
    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session, Domain)

    async def get_by_hostname(self, hostname: str) -> Domain | None:
        statement = select(Domain).where(
            Domain.hostname == hostname.casefold().rstrip(".")
        )
        return await self.session.scalar(statement)

    async def upsert_many(
        self, records: Sequence[DomainUpsert]
    ) -> dict[str, Domain]:
        """Atomically upsert normalized domains while preserving verified state."""

        if not records:
            return {}

        result: dict[str, Domain] = {}
        for allow_advance in (True, False):
            subset = [
                item
                for item in records
                if item.allow_last_seen_advance is allow_advance
            ]
            if not subset:
                continue
            ordered = sorted(subset, key=lambda item: item.hostname.casefold())
            values = [
                {
                    "id": uuid4(),
                    "hostname": item.hostname.casefold().rstrip("."),
                    "registrable_domain": item.registrable_domain.casefold().rstrip(
                        "."
                    ),
                    "verification_status": item.verification_status,
                    "verification_provider": item.verification_provider,
                    "verification_reference": item.verification_reference,
                    "first_seen_at": item.observed_at,
                    "last_seen_at": item.observed_at,
                }
                for item in ordered
            ]
            insert_stmt = pg_insert(Domain).values(values)
            excluded = insert_stmt.excluded
            last_seen_expr = (
                func.greatest(Domain.last_seen_at, excluded.last_seen_at)
                if allow_advance
                else Domain.last_seen_at
            )
            already_verified = Domain.verification_status == "verified"
            statement = insert_stmt.on_conflict_do_update(
                index_elements=["hostname"],
                set_={
                    "verification_status": case(
                        (already_verified, "verified"),
                        else_=excluded.verification_status,
                    ),
                    "verification_provider": case(
                        (already_verified, Domain.verification_provider),
                        else_=excluded.verification_provider,
                    ),
                    "verification_reference": case(
                        (already_verified, Domain.verification_reference),
                        else_=excluded.verification_reference,
                    ),
                    "first_seen_at": Domain.first_seen_at,
                    "last_seen_at": last_seen_expr,
                    "updated_at": func.now(),
                },
            ).returning(Domain)
            rows = (await self.session.scalars(statement)).all()
            for row in rows:
                result[row.hostname] = row

        await self.session.flush()
        return result

    async def link_verified_advertisements(
        self, links: Sequence[tuple[UUID, UUID]]
    ) -> int:
        """Associate ads with verified domains only; database FK enforces status."""

        if not links:
            return 0

        ordered = sorted(set(links))
        values = [
            {
                "advertisement_id": advertisement_id,
                "domain_id": domain_id,
                "domain_verification_status": "verified",
            }
            for advertisement_id, domain_id in ordered
        ]
        statement = (
            pg_insert(advertisement_domains)
            .values(values)
            .on_conflict_do_nothing(
                index_elements=["advertisement_id", "domain_id"]
            )
            .returning(advertisement_domains.c.advertisement_id)
        )
        rows = (await self.session.execute(statement)).all()
        await self.session.flush()
        return len(rows)
