"""Health and database readiness endpoints (TASK 15)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from backend.app.db.health import check_search_database
from backend.app.db.session import session_transaction

router = APIRouter(tags=["health"])


class HealthStatusResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str = "toolnet-ads-search"
    database: Literal["not_checked", "ok"] = "not_checked"


@router.get("/health", response_model=HealthStatusResponse)
async def health_check() -> HealthStatusResponse:
    """Process liveness probe; performs zero DB or upstream network I/O."""
    return HealthStatusResponse(status="ok", database="not_checked")


@router.get("/ready", response_model=HealthStatusResponse)
async def readiness_check() -> HealthStatusResponse:
    """Database connectivity readiness probe using dedicated ADS Search pool."""
    async with session_transaction() as session:
        await check_search_database(session)
    return HealthStatusResponse(status="ok", database="ok")
