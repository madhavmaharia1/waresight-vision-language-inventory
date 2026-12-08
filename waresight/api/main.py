"""FastAPI application factory for the WareSight web API."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ..config import Settings, env, env_bool
from ..db import InventoryDB
from ..migrations import apply_migrations
from ..seed import seed_if_empty
from .deps import RateLimiter, runtime_settings
from .media import MediaStore
from .problems import install_handlers
from .sse import SSEHub


def _env_bool(name: str, default: bool) -> bool:
    return env_bool(name, default)


def _init_database(app: FastAPI, seed: bool | None = None) -> None:
    state = app.state
    if state.db_path == ":memory:":
        if state.shared_db is None:
            state.shared_db = InventoryDB(":memory:")
        db = state.shared_db
        owns = False
    else:
        db = InventoryDB(state.db_path)
        owns = True
    try:
        apply_migrations(db)
        if seed is None:
            seed = _env_bool("WARESIGHT_AUTO_SEED", True)
        if seed:
            seed_if_empty(db, state.settings, state.media)
    finally:
        if owns:
            db.close()


def create_app(*, settings: Settings | None = None, db_path: str | None = None,
               media_dir: str | None = None, auth_mode: str | None = None,
               mock_mode: bool | None = None, seed: bool | None = None,
               reader=None, agent_client=None, eager: bool = True) -> FastAPI:
    settings = settings or Settings.from_env()
    db_path = db_path or settings.db_path or "waresight.db"
    media_dir = media_dir or env("WARESIGHT_MEDIA_DIR", "media")
    auth_mode = auth_mode or env("WARESIGHT_AUTH", "local")
    if auth_mode not in {"local", "off"}:
        auth_mode = "local"
    if mock_mode is None:
        mock_mode = _env_bool("WARESIGHT_MOCK", True)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _init_database(app, seed)
        yield
        if app.state.db_path == ":memory:" and app.state.shared_db is not None:
            app.state.shared_db.close()
            app.state.shared_db = None

    app = FastAPI(title="WareSight API", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.db_path = db_path
    app.state.shared_db = InventoryDB(":memory:") if db_path == ":memory:" else None
    app.state.media_dir = media_dir
    app.state.media = MediaStore(media_dir)
    app.state.hub = SSEHub()
    app.state.rate = RateLimiter()
    app.state.idempotency = {}
    app.state.login_attempts = {}
    app.state.chat_stops = {}
    app.state.model_status = {}
    app.state.reader = reader
    app.state.agent_client = agent_client
    app.state.mock_mode = bool(mock_mode)
    app.state.embedder = None      # created on first knowledge use: loading it costs seconds
    app.state.knowledge = None
    app.state.auth_mode = auth_mode

    install_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in os.environ.get(
            "WARESIGHT_CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,"
            "http://127.0.0.1:4173").split(",") if o.strip()],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["ETag"],
    )

    from .routers import (admin, alerts, annotation, audits, auth, cameras, chat, eval_runs, events,
                          jobs, knowledge, review, skus, slots, stream, system, zones)
    for module in (auth, admin, system, zones, cameras, slots, events, review, skus, jobs, chat,
                   alerts, audits, eval_runs, annotation, knowledge, stream):
        app.include_router(module.router, prefix="/api/v1")

    if eager:
        _init_database(app, seed)
    return app


# Importing the module must not touch the user's database; uvicorn runs the lifespan on startup.
app = create_app(eager=False)
