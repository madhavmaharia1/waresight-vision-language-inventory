from __future__ import annotations

import json
import platform
import sys
import time
import urllib.request
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings, runtime_settings
from ..problems import Problem
from ..serializers import Serializer, iso

router = APIRouter(tags=["system"])

VERSION = "1.0.0"


class SettingsBody(BaseModel):
    rollout_mode: Literal["shadow", "assisted", "trusted"]
    commit_streak: int = Field(ge=1, le=10)
    min_confidence: float = Field(ge=0, le=1)
    parallel_reads: int = Field(ge=1, le=16)
    max_image_side: int = Field(ge=64, le=4096)
    temperature: float = Field(ge=0, le=2)
    stale_after_s: int = Field(ge=1)
    frame_retention_days: int = Field(ge=1)
    timezone: str
    slack_webhook_configured: bool


def _thinking(extra_body: dict) -> str:
    value = (extra_body or {}).get("chat_template_kwargs", {}).get("enable_thinking")
    if value is False:
        return "off"
    if value is True:
        return "on"
    return "unknown"


def _probe(endpoint) -> tuple[str, int | None, list[str], str | None]:
    t0 = time.perf_counter()
    try:
        req = urllib.request.Request(endpoint.base_url.rstrip("/") + "/models",
                                     headers={"Authorization": f"Bearer {endpoint.api_key}"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            payload = json.loads(resp.read().decode() or "{}")
        models = [m.get("id") for m in payload.get("data", []) if m.get("id")]
        return "up", int((time.perf_counter() - t0) * 1000), models, None
    except Exception as exc:
        return "down", None, [], f"{type(exc).__name__}: {exc}"


def model_status(state, role: str, check: bool = False) -> dict:
    endpoint = state.settings.vision if role == "vision" else state.settings.agent
    cached = state.model_status.get(role, {})
    if check or not cached:
        if state.mock_mode:
            status, latency, models, error = "up", 1, [endpoint.model], None
        else:
            status, latency, models, error = _probe(endpoint)
        cached = {"status": status, "latency_ms": latency, "served_models": models,
                  "last_checked_at": iso(datetime.now(timezone.utc).isoformat()), "error": error}
        state.model_status[role] = cached
    return {
        "role": role, "base_url": endpoint.base_url, "model": endpoint.model,
        "status": cached.get("status", "unknown"), "latency_ms": cached.get("latency_ms"),
        "served_models": cached.get("served_models", []),
        "extra_body": endpoint.extra_body, "max_tokens": endpoint.max_tokens,
        "thinking": _thinking(endpoint.extra_body),
        "last_checked_at": cached.get("last_checked_at"), "error": cached.get("error"),
    }


@router.get("/health")
async def get_health(request: Request, db: InventoryDB = Depends(get_db)):
    try:
        db.conn.execute("SELECT 1").fetchone()
        db_ok = True
    except Exception:
        db_ok = False
    return {"status": "ok" if db_ok else "down", "version": VERSION,
            "db_ok": db_ok, "mock_mode": request.app.state.mock_mode}


@router.get("/meta")
async def get_meta(request: Request, db: InventoryDB = Depends(get_db),
                   principal: Principal = Depends(require_role("viewer"))):
    settings = runtime_settings(db, request.app.state.settings)
    return {
        "version": VERSION, "mock_mode": request.app.state.mock_mode,
        "rollout_mode": settings.get("rollout_mode", "assisted"),
        "auth_mode": request.app.state.auth_mode,
        "timezone": settings.get("timezone", "Asia/Dubai"),
        "features": {"chat": True, "alerts": True, "audit": True, "annotation": True,
                     "evaluation": True, "calibration": True, "approvals": True},
        "limits": {"max_upload_mb": 15, "chat_max_chars": 4000},
    }


@router.get("/summary")
async def get_summary(db: InventoryDB = Depends(get_db),
                      settings: dict = Depends(get_runtime_settings),
                      principal: Principal = Depends(require_role("viewer"))):
    return Serializer(db, settings).summary()


METRICS = ("occupied_slots", "events", "review_items", "read_failures",
           "read_latency_p50", "read_latency_p95", "parse_retries")


@router.get("/timeseries")
async def get_timeseries(metric: str = Query(...), bucket: str = "1h",
                         from_: str | None = Query(default=None, alias="from"),
                         to: str | None = None, zone_id: str | None = None,
                         db: InventoryDB = Depends(get_db),
                         settings: dict = Depends(get_runtime_settings),
                         principal: Principal = Depends(require_role("viewer"))):
    if metric not in METRICS:
        raise Problem(422, f"Unknown metric {metric}.", code="validation_error")
    if bucket not in {"5m", "1h", "1d"}:
        raise Problem(422, f"Unknown bucket {bucket}.", code="validation_error")
    return Serializer(db, settings).timeseries(metric, bucket, from_, to, zone_id)


@router.get("/system/models")
async def list_model_endpoints(request: Request,
                               principal: Principal = Depends(require_role("viewer"))):
    return [model_status(request.app.state, "vision"), model_status(request.app.state, "agent")]


@router.post("/system/models/{role}/test")
async def test_model_endpoint(role: str, request: Request,
                              principal: Principal = Depends(require_role("admin"))):
    if role not in {"vision", "agent"}:
        raise Problem(404, f"No model role {role}.", code="model_not_found")
    return model_status(request.app.state, role, check=True)


@router.get("/system/settings")
async def get_settings(settings: dict = Depends(get_runtime_settings),
                       principal: Principal = Depends(require_role("viewer"))):
    return {k: settings[k] for k in (
        "rollout_mode", "commit_streak", "min_confidence", "parallel_reads", "max_image_side",
        "temperature", "stale_after_s", "frame_retention_days", "timezone",
        "slack_webhook_configured")}


@router.put("/system/settings")
async def update_settings(body: SettingsBody, request: Request,
                          db: InventoryDB = Depends(get_db),
                          principal: Principal = Depends(require_role("admin"))):
    before = runtime_settings(db, request.app.state.settings)
    payload = body.model_dump()
    payload.pop("slack_webhook_configured", None)
    for key, value in payload.items():
        db.set_setting(key, value, principal.username)
    db.add_audit_log(principal.username, "settings.update", None,
                     {k: {"from": before.get(k), "to": v} for k, v in payload.items()})
    after = runtime_settings(db, request.app.state.settings)
    request.app.state.hub.publish("config.changed", {"keys": list(payload), "settings": after})
    return {k: after[k] for k in (
        "rollout_mode", "commit_streak", "min_confidence", "parallel_reads", "max_image_side",
        "temperature", "stale_after_s", "frame_retention_days", "timezone",
        "slack_webhook_configured")}


@router.get("/system/models/config")
async def get_model_config(request: Request,
                           principal: Principal = Depends(require_role("admin"))):
    """The effective per-role model configuration (config.yaml + env overrides), secrets omitted."""
    s = request.app.state.settings
    def dump(ep):
        return {
            "base_url": ep.base_url, "model": ep.model, "temperature": ep.temperature,
            "top_p": ep.top_p, "top_k": ep.top_k, "min_p": ep.min_p,
            "repeat_penalty": ep.repeat_penalty, "max_tokens": ep.max_tokens,
            "request_timeout_s": ep.request_timeout_s, "extra_body": ep.extra_body,
        }
    return {
        "vision": {**dump(s.vision), "max_image_side": s.max_image_side,
                   "parallel_reads": s.parallel_reads},
        "agent": dump(s.agent),
        "commit_streak": s.commit_streak,
        "min_confidence": s.min_confidence,
        "config_file": "config.yaml",
    }


@router.get("/system/env")
async def get_env_snapshot(principal: Principal = Depends(require_role("admin"))):
    import PIL
    return {
        "platform": platform.platform(), "machine": platform.machine(),
        "python": sys.version.split()[0], "cpu_count": __import__("os").cpu_count(),
        "packages": {"pillow": PIL.__version__},
        "generated_at": iso(datetime.now(timezone.utc).isoformat()),
    }
