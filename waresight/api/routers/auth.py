from __future__ import annotations

import time

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel

from ...db import InventoryDB
from ..auth import (Principal, clear_session_cookie, create_session, get_principal,
                    me_json, set_session_cookie, verify_password)
from ..deps import get_db
from ..problems import Problem

router = APIRouter(prefix="/auth", tags=["auth"])
_WINDOW = 60.0
_MAX_ATTEMPTS = 8


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/login")
async def login(body: LoginRequest, request: Request, response: Response,
                db: InventoryDB = Depends(get_db)):
    state = request.app.state
    if state.auth_mode == "off":
        return {"user_id": "u-off", "username": "admin", "role": "admin",
                "csrf_token": "off", "auth_mode": "off"}
    now = time.monotonic()
    bucket = state.login_attempts.setdefault(body.username, [])
    bucket[:] = [t for t in bucket if now - t < _WINDOW]
    if len(bucket) >= _MAX_ATTEMPTS:
        raise Problem(429, "Too many login attempts. Try again in a minute.", code="rate_limited")
    user = db.get_user_by_username(body.username)
    if not user or user["disabled"] or not verify_password(body.password, user["password_hash"]):
        bucket.append(now)
        raise Problem(401, "Invalid username or password.", code="invalid_credentials")
    bucket.clear()
    session_id, csrf = create_session(db, user["user_id"])
    set_session_cookie(response, session_id)
    return {"user_id": user["user_id"], "username": user["username"], "role": user["role"],
            "csrf_token": csrf, "auth_mode": "local"}


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response,
                 principal: Principal = Depends(get_principal),
                 db: InventoryDB = Depends(get_db)):
    session_id = request.cookies.get("waresight_session")
    if session_id:
        db.delete_session(session_id)
    clear_session_cookie(response)
    return Response(status_code=204)


@router.get("/me")
async def get_me(principal: Principal = Depends(get_principal)):
    return me_json(principal)
