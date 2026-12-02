"""Versioned /api/v1 router assembly (TASK 15)."""

from fastapi import APIRouter

from backend.app.api.v1.routers.admin import router as admin_router
from backend.app.api.v1.routers.analytics import router as analytics_router
from backend.app.api.v1.routers.auth import router as auth_router
from backend.app.api.v1.routers.campaigns import router as campaigns_router
from backend.app.api.v1.routers.health import router as health_router
from backend.app.api.v1.routers.history_favorites import (
    favorites_router,
    history_router,
)
from backend.app.api.v1.routers.media_downloads import router as media_downloads_router
from backend.app.api.v1.routers.search import discovery_router, search_router
from backend.app.api.v1.routers.subscriptions import (
    subscriptions_router,
    webhooks_router,
)
from backend.app.api.v1.routers.users import router as users_router

api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(auth_router)
api_v1_router.include_router(users_router)
api_v1_router.include_router(subscriptions_router)
api_v1_router.include_router(webhooks_router)
api_v1_router.include_router(search_router)
api_v1_router.include_router(discovery_router)
api_v1_router.include_router(analytics_router)
api_v1_router.include_router(history_router)
api_v1_router.include_router(favorites_router)
api_v1_router.include_router(campaigns_router)
api_v1_router.include_router(media_downloads_router)
api_v1_router.include_router(admin_router)

__all__ = ["api_v1_router"]
