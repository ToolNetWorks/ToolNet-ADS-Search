"""Domain exceptions for Fanpage analysis (re-exported for modular imports)."""

from backend.app.services.analytics.exceptions import (
    AmbiguousFanpageError,
    FanpageAnalysisError,
    FanpageNotFoundError,
    InvalidFanpageQueryError,
)

__all__ = [
    "AmbiguousFanpageError",
    "FanpageAnalysisError",
    "FanpageNotFoundError",
    "InvalidFanpageQueryError",
]
