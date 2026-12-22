"""DIP-73: Telegram notification settings, test message and delivery log."""
from __future__ import annotations

import asyncio
import sqlite3
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from .alerts import ALERT_ID
from .telegram import TelegramNotifier, TelegramSettings, save_settings


def notification_router(notifier: TelegramNotifier) -> APIRouter:
    router = APIRouter(prefix="/api/notifications/telegram", tags=["notifications"])

    def view(settings: TelegramSettings) -> dict:
        # Only whether a token exists; the token itself never leaves the environment.
        return {**settings.model_dump(), "token_configured": notifier.token_provider() is not None}

    @router.get("")
    def get_settings() -> dict:
        """Current settings and whether MOVDET_TELEGRAM_BOT_TOKEN is set (bool only)."""
        return view(notifier.settings())

    @router.put("", responses={422: {"description": "Invalid settings"}})
    def put_settings(settings: TelegramSettings) -> dict:
        """Replace the settings; written atomically to <alerts_root>/telegram.json."""
        try:
            save_settings(notifier.root, settings)
        except OSError:
            raise HTTPException(503, {"code": "notification_settings_unavailable"}) from None
        return view(settings)

    @router.post("/test", responses={409: {"description": "token_missing or chat_id_missing"},
                                     429: {"description": "rate_limited"},
                                     502: {"description": "Telegram delivery failed (error code only)"}})
    async def send_test() -> dict:
        """Send a text message to the configured recipient now (works while alerts are disabled)."""
        try:
            result = await asyncio.to_thread(notifier.send_test)
        except (sqlite3.Error, OSError):
            raise HTTPException(503, {"code": "delivery_log_unavailable"}) from None
        if result["status"] == "sent":
            return result
        code = {"rate_limited": 429}.get(result["status"],
                                         409 if result["reason"] in {"token_missing", "chat_id_missing"} else 502)
        raise HTTPException(code, {"code": result["reason"], "status": result["status"]})

    @router.get("/deliveries")
    def deliveries(alert_id: str | None = Query(None, max_length=32),
                   status: Literal["sending", "sent", "filtered", "rate_limited", "failed"] | None = None,
                   limit: int = Query(50, ge=1, le=200)) -> dict:
        """Delivery decisions, newest first. Contains no token, URL or message text."""
        if alert_id is not None and ALERT_ID.fullmatch(alert_id) is None:
            raise HTTPException(422, "alert_id must be a 32-character alert ID.")
        try:
            return {"deliveries": notifier.log.list(alert_id=alert_id, status=status, limit=limit)}
        except (sqlite3.Error, OSError):
            raise HTTPException(503, {"code": "delivery_log_unavailable"}) from None

    return router
