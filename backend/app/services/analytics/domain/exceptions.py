"""Domain exceptions for Domain Analyzer (re-exported for modular imports)."""

from backend.app.services.analytics.exceptions import (
    DomainAnalysisError,
    DomainNotFoundError,
    ExcludedDomainError,
    InvalidDomainInputError,
)

__all__ = [
    "DomainAnalysisError",
    "DomainNotFoundError",
    "ExcludedDomainError",
    "InvalidDomainInputError",
]
