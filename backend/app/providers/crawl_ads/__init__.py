"""Independent internal REST provider; no dependency on the crawler project."""

from backend.app.providers.crawl_ads.client import CrawlAdsProvider

__all__ = ["CrawlAdsProvider"]
