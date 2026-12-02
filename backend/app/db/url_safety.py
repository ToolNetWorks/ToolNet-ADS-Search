"""Compatibility import; public URL sanitization is a shared utility."""

from backend.app.utils.url_safety import public_url_for_storage

__all__ = ["public_url_for_storage"]
