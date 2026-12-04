"""FastAPI composition root; application construction performs no I/O."""

from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from backend.app.api.error_handlers import register_error_handlers
from backend.app.api.v1 import api_v1_router
from backend.app.core.config import get_settings
from backend.app.core.logging import configure_logging
from backend.app.middleware import register_security_middleware
from backend.app.providers.crawl_ads import CrawlAdsProvider
from backend.app.providers.meta_official.client import MetaOfficialClient
from backend.app.providers.meta_official.normalization import PROVIDER
from backend.app.services.collector.policy import configured_source_policies
from backend.app.services.search.crawl_routing import CrawlAdsRouting
from backend.app.services.search.provider_routing import OfficialFirstRouting


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
        settings = get_settings()
        policies = configured_source_policies(settings)
        app.state.gateway_http = client
        crawl = CrawlAdsRouting(CrawlAdsProvider(settings, client), policies)
        app.state.ads_routing = OfficialFirstRouting(
            MetaOfficialClient(settings, client),
            policies.get(PROVIDER), policies=policies, crawl=crawl,
        )
        yield


def create_app() -> FastAPI:
    """Construct the API shell without connecting to databases or providers."""

    settings = get_settings()
    configure_logging()
    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        debug=settings.debug,
        lifespan=lifespan,
    )
    register_security_middleware(application, settings)
    register_error_handlers(application)
    application.include_router(api_v1_router, prefix=settings.api_prefix)
    return application


app = create_app()
