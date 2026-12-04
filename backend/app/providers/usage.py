"""Attribute actual outbound HTTP attempts, including cache reads, to their caller."""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from backend.app.core.logging import get_logger

_usage: ContextVar[Counter[str] | None] = ContextVar("ads_provider_usage", default=None)


@contextmanager
def count_provider_requests() -> Iterator[Counter[str]]:
    counts: Counter[str] = Counter()
    token = _usage.set(counts)
    try:
        yield counts
    finally:
        _usage.reset(token)


def record_provider_request(provider: str, operation: str, *, cache_only: bool = False) -> None:
    counts = _usage.get()
    if counts is not None:
        counts[provider] += 1
    get_logger(__name__).info("ads_provider_request", provider=provider, operation=operation, cache_only=cache_only)
