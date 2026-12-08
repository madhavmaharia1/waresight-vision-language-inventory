"""Request-scoped dependencies and runtime settings."""
from __future__ import annotations

import time
from typing import Iterator

from fastapi import Depends, Request

from ..db import InventoryDB
from ..migrations import apply_migrations

DEFAULT_SETTINGS = {
    "rollout_mode": "assisted",
    "commit_streak": 2,
    "min_confidence": 0.5,
    "parallel_reads": 1,
    "max_image_side": 1280,
    "temperature": 0.0,
    "stale_after_s": 1800,
    "frame_retention_days": 14,
    "timezone": "Asia/Dubai",
}


def open_db(app) -> InventoryDB:
    """Open a connection matching the app configuration (shared for ``:memory:``)."""
    if app.state.db_path == ":memory:":
        return app.state.shared_db
    db = InventoryDB(app.state.db_path)
    apply_migrations(db)
    return db


def get_db(request: Request) -> Iterator[InventoryDB]:
    app = request.app
    if app.state.db_path == ":memory:":
        yield app.state.shared_db
        return
    db = InventoryDB(app.state.db_path)
    apply_migrations(db)
    try:
        yield db
    finally:
        db.close()


def runtime_settings(db: InventoryDB, base=None) -> dict:
    out = dict(DEFAULT_SETTINGS)
    if base is not None:
        out.update({
            "commit_streak": base.commit_streak,
            "min_confidence": base.min_confidence,
            "parallel_reads": base.parallel_reads,
            "max_image_side": base.max_image_side,
            "temperature": base.temperature,
        })
    stored = db.all_settings()
    webhook = stored.pop("slack_webhook", None)
    out.update({k: v for k, v in stored.items() if k in DEFAULT_SETTINGS})
    out["slack_webhook_configured"] = bool(webhook)
    return out


def get_runtime_settings(request: Request, db: InventoryDB = Depends(get_db)) -> dict:
    out = runtime_settings(db, request.app.state.settings)
    out["mock_mode"] = bool(getattr(request.app.state, "mock_mode", False))
    return out


def get_media(request: Request):
    return request.app.state.media


def get_hub(request: Request):
    return request.app.state.hub


class RateLimiter:
    """Small in-process token bucket for L1 actions (per user)."""

    def __init__(self, capacity: int = 30, window_s: float = 60.0):
        self.capacity = capacity
        self.window_s = window_s
        self._hits: dict[str, list[float]] = {}

    def allow(self, key: str) -> tuple[bool, float]:
        now = time.monotonic()
        hits = self._hits.setdefault(key, [])
        hits[:] = [t for t in hits if now - t < self.window_s]
        if len(hits) >= self.capacity:
            retry = max(1.0, self.window_s - (now - hits[0]))
            return False, retry
        hits.append(now)
        return True, 0.0
