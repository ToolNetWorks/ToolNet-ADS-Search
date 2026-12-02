"""Durable, private single-consumer job spool for explicitly authorized sync work."""

from __future__ import annotations

import asyncio
import hashlib
import os
from itertools import islice
from pathlib import Path

from backend.app.core.exceptions import ToolNetError
from backend.app.services.collector.synchronization import (
    AdsSynchronizationService,
    SyncRequest,
)


class CollectorQueueService:
    """No scans or automatic retries; ambiguous interrupted requests need operator review."""

    def __init__(
        self, directory: Path, synchronization: AdsSynchronizationService
    ) -> None:
        self.directory = directory
        self.synchronization = synchronization

    async def enqueue(self, request: SyncRequest) -> str:
        self.synchronization.policy_registry.require_storable(
            request.provider, country_code=request.country
        )
        idempotency_key = request.idempotency_key
        if idempotency_key is None or not idempotency_key.strip():
            raise ValueError("An explicit idempotency_key is required")
        if request.is_automatic:
            raise ValueError("The acceptance queue accepts explicit requests only")
        return await asyncio.to_thread(self._enqueue, request)

    def _enqueue(self, request: SyncRequest) -> str:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        idempotency_key = request.idempotency_key
        if idempotency_key is None:
            raise ValueError("An explicit idempotency_key is required")
        key = hashlib.sha256(idempotency_key.encode()).hexdigest()
        if any(self.directory.glob(f"{key}.*")):
            return key
        temporary = self.directory / f"{key}.tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(request.model_dump_json())
            handle.flush()
            os.fsync(handle.fileno())
        temporary.rename(self.directory / f"{key}.pending")
        return key

    def _claim(self) -> Path | None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with os.scandir(self.directory) as entries:
            for item in islice(entries, 500):
                if not item.name.endswith(".pending") or not item.is_file(
                    follow_symlinks=False
                ):
                    continue
                candidate = Path(item.path)
                claimed = candidate.with_suffix(".running")
                candidate.rename(claimed)
                return claimed
        return None

    async def run_once(self) -> dict[str, str | int]:
        claimed = await asyncio.to_thread(self._claim)
        if claimed is None:
            return {"status": "idle", "processed": 0}
        try:
            request = SyncRequest.model_validate_json(
                await asyncio.to_thread(claimed.read_text)
            )
            result = await self.synchronization.synchronize(request)
        except ToolNetError as exc:
            await asyncio.to_thread(claimed.rename, claimed.with_suffix(".failed"))
            return {"status": "failed", "processed": 1, "error_code": exc.code}
        await asyncio.to_thread(claimed.rename, claimed.with_suffix(".done"))
        return {
            "status": result.status,
            "processed": 1,
            "inserted": result.counts.records_inserted,
            "updated": result.counts.records_updated,
            "gateway_requests": result.gateway_requests_made,
        }
