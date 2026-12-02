#!/usr/bin/env python3
"""Create the initial real admin through AuthService; keep credentials out of output."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
from pathlib import Path

from backend.app.db.session import dispose_search_database
from backend.app.services.auth import AuthService
from backend.app.services.auth.schemas import RegisterRequest
from backend.app.services.subscriptions import SubscriptionService
from backend.app.services.subscriptions.schemas import SubscriptionPlanCreate


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True)
    parser.add_argument("--credentials-file", type=Path, required=True)
    parser.add_argument(
        "--acceptance",
        action="store_true",
        help="Provision a private acceptance subscription without payments",
    )
    args = parser.parse_args()
    password = secrets.token_urlsafe(32) + "aA9!"
    # Reserve the file before creating a DB user so an existing password is never lost.
    descriptor = os.open(
        args.credentials_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
    )
    created = False
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump({"email": args.email, "password": password}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        user = await AuthService().bootstrap_admin(
            RegisterRequest(
                email=args.email,
                password=password,
                full_name="ToolNet ADS Search Administrator",
                workspace_name="ToolNet Operations",
            )
        )
        if args.acceptance:
            subscriptions = SubscriptionService()
            await subscriptions.seed_plans(
                [
                    SubscriptionPlanCreate(
                        plan_code="free",
                        display_name="Local ADS Library",
                        daily_image_recognition_limit=0,
                        daily_video_recognition_limit=0,
                        daily_upstream_refresh_limit=0,
                    ),
                    SubscriptionPlanCreate(
                        plan_code="acceptance",
                        display_name="ToolNet Acceptance",
                        is_public=False,
                        daily_search_limit=100,
                        daily_upstream_refresh_limit=2,
                        daily_media_download_limit=20,
                        can_use_advanced_filters=True,
                        can_use_competitor_analytics=True,
                        can_use_campaign_builder=True,
                        can_export_campaign_plan=True,
                        can_download_video=True,
                        notes="Operator acceptance; no bank transaction or payment record.",
                    ),
                ]
            )
            await subscriptions.assign_plan(
                tenant_id=user.tenant_id,
                plan_code="acceptance",
                duration_days=30,
                source_reference="operator_authorized_vps_acceptance_2026_12_03",
            )
        created = True
        print(f"Admin created: role={user.role}; credentials saved to the private file")
    finally:
        await dispose_search_database()
        if not created:
            args.credentials_file.unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(main())
