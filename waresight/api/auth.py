"""Local users, sessions, CSRF and API keys."""
from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, Request

from ..db import InventoryDB
from .deps import get_db
from .problems import Problem

ROLE_RANK = {"viewer": 0, "operator": 1, "reviewer": 2, "admin": 3}
SESSION_COOKIE = "waresight_session"
SESSION_HOURS = 12
_PBKDF2_ROUNDS = 200_000


# ---- passwords ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), _PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${salt}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def new_csrf() -> str:
    return secrets.token_urlsafe(24)


# ---- principal ---------------------------------------------------------------------------
@dataclass
class Principal:
    user_id: str
    username: str
    role: str
    csrf_token: str
    auth_mode: str
    via_api_key: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def _auth_mode(request: Request) -> str:
    return getattr(request.app.state, "auth_mode", "local")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _expired(value: str) -> bool:
    try:
        return datetime.fromisoformat(value) <= _now()
    except (ValueError, TypeError):
        return True


async def get_principal(request: Request, db: InventoryDB = Depends(get_db)) -> Principal:
    mode = _auth_mode(request)
    if mode == "off":
        principal = Principal("u-off", "admin", "admin", "off", "off")
        _check_csrf(request, principal)
        return principal

    principal: Principal | None = None
    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        key = auth_header.split(" ", 1)[1].strip()
        row = db.find_api_key(hash_api_key(key))
        if row:
            db.touch_api_key(row["key_id"])
            principal = Principal(row["key_id"], row["name"], row["role"], "", "local", True)
    if principal is None:
        session_id = request.cookies.get(SESSION_COOKIE)
        if session_id:
            session = db.get_session(session_id)
            if session and not _expired(session["expires_at"]):
                user = db.get_user(session["user_id"])
                if user and not user["disabled"]:
                    principal = Principal(user["user_id"], user["username"], user["role"],
                                          session["csrf_token"], "local")
    if principal is None:
        raise Problem(401, "Sign in to continue.", code="authentication_required")
    _check_csrf(request, principal)
    return principal


def _check_csrf(request: Request, principal: Principal) -> None:
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    if principal.auth_mode == "off" or principal.via_api_key:
        return
    token = request.headers.get("x-csrf-token", "")
    if not token or not hmac.compare_digest(token, principal.csrf_token):
        raise Problem(403, "Missing or invalid CSRF token.", code="csrf_invalid")


def require_role(min_role: str):
    minimum = ROLE_RANK[min_role]

    async def _dep(principal: Principal = Depends(get_principal)) -> Principal:
        if ROLE_RANK.get(principal.role, -1) < minimum:
            raise Problem(403, f"This action needs the {min_role} role.", code="role_too_low")
        return principal

    return _dep


# ---- session helpers ---------------------------------------------------------------------
def create_session(db: InventoryDB, user_id: str) -> tuple[str, str]:
    session_id = secrets.token_urlsafe(32)
    csrf = new_csrf()
    expires = (_now() + timedelta(hours=SESSION_HOURS)).isoformat(timespec="seconds")
    db.add_session(session_id, user_id, csrf, expires)
    return session_id, csrf


def me_json(principal: Principal) -> dict:
    return {"user_id": principal.user_id, "username": principal.username,
            "role": principal.role, "csrf_token": principal.csrf_token,
            "auth_mode": principal.auth_mode}


def set_session_cookie(response, session_id: str) -> None:
    response.set_cookie(SESSION_COOKIE, session_id, max_age=SESSION_HOURS * 3600,
                        httponly=True, samesite="lax", path="/")


def clear_session_cookie(response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
