"""Users, API keys, audit log and integrations."""
from __future__ import annotations

import json
import secrets
import urllib.error
import urllib.request
from typing import Any

from fastapi import APIRouter, Body, Depends

from ...db import InventoryDB
from ..auth import Principal, hash_api_key, hash_password, require_role
from ..deps import get_db
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import iso

router = APIRouter(tags=["auth"])

_ROLES = {"viewer", "operator", "reviewer", "admin"}


def _user(row: dict) -> dict:
    return {"user_id": row["user_id"], "username": row["username"], "role": row["role"],
            "disabled": bool(row["disabled"]), "created_at": iso(row["created_at"])}


def _key(row: dict, secret: str | None = None) -> dict:
    out = {"key_id": row["key_id"], "name": row["name"], "role": row["role"],
           "created_at": iso(row["created_at"]), "last_used_at": iso(row["last_used_at"]),
           "revoked_at": iso(row["revoked_at"])}
    if secret is not None:
        out["secret"] = secret
    return out


def _log(row: dict) -> dict:
    return {"id": row["id"], "ts": iso(row["ts"]), "actor": row["actor"],
            "action": row["action"], "target": row["target"],
            "detail": row.get("detail") or {}}


@router.get("/users")
async def list_users(db: InventoryDB = Depends(get_db),
                     principal: Principal = Depends(require_role("admin"))):
    return [_user(u) for u in db.list_users()]


@router.post("/users", status_code=201)
async def create_user(body: dict = Body(...), db: InventoryDB = Depends(get_db),
                      principal: Principal = Depends(require_role("admin"))):
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    role = str(body.get("role") or "viewer")
    if not username:
        raise Problem(422, "username is required.", code="validation_error")
    if len(password) < 8:
        raise Problem(422, "The password must be at least 8 characters.", code="validation_error")
    if role not in _ROLES:
        raise Problem(422, "Unknown role.", code="validation_error")
    if db.get_user_by_username(username):
        raise Problem(409, f"User {username} already exists.", code="username_taken")
    user_id = f"u-{secrets.token_hex(6)}"
    db.add_user(user_id, username, hash_password(password), role)
    db.add_audit_log(principal.username, "user.create", user_id, {"username": username, "role": role})
    row = db.get_user(user_id)
    return _user(row)


@router.patch("/users/{user_id}")
async def update_user(user_id: str, body: dict = Body(...), db: InventoryDB = Depends(get_db),
                      principal: Principal = Depends(require_role("admin"))):
    row = db.get_user(user_id)
    if not row:
        raise Problem(404, f"No user {user_id}.", code="user_not_found")
    fields: dict[str, Any] = {}
    if "role" in body:
        if body["role"] not in _ROLES:
            raise Problem(422, "Unknown role.", code="validation_error")
        fields["role"] = body["role"]
    if "disabled" in body:
        fields["disabled"] = int(bool(body["disabled"]))
    if "password" in body:
        password = str(body.get("password") or "")
        if len(password) < 8:
            raise Problem(422, "The password must be at least 8 characters.", code="validation_error")
        fields["password_hash"] = hash_password(password)
    if fields:
        db.update_user(user_id, **fields)
        db.add_audit_log(principal.username, "user.update", user_id,
                         {k: ("***" if k == "password_hash" else v) for k, v in fields.items()})
    return _user(db.get_user(user_id))


@router.get("/api-keys")
async def list_api_keys(db: InventoryDB = Depends(get_db),
                        principal: Principal = Depends(require_role("admin"))):
    rows = db.conn.execute("SELECT * FROM api_keys ORDER BY created_at DESC").fetchall()
    return [_key(dict(r)) for r in rows]


@router.post("/api-keys", status_code=201)
async def create_api_key(body: dict = Body(...), db: InventoryDB = Depends(get_db),
                         principal: Principal = Depends(require_role("admin"))):
    name = str(body.get("name") or "").strip()
    role = str(body.get("role") or "viewer")
    if not name:
        raise Problem(422, "Name the API key.", code="validation_error")
    if role not in _ROLES:
        raise Problem(422, "Unknown role.", code="validation_error")
    secret = "wsk_" + secrets.token_urlsafe(24)
    key_id = f"key-{secrets.token_hex(6)}"
    db.conn.execute(
        """INSERT INTO api_keys(key_id,name,key_hash,role,created_at) VALUES (?,?,?,?,?)""",
        (key_id, name, hash_api_key(secret), role, db.clock()))
    db.commit()
    db.add_audit_log(principal.username, "api_key.create", key_id, {"name": name, "role": role})
    row = db.conn.execute("SELECT * FROM api_keys WHERE key_id=?", (key_id,)).fetchone()
    return _key(dict(row), secret=secret)


@router.delete("/api-keys/{key_id}", status_code=204)
async def revoke_api_key(key_id: str, db: InventoryDB = Depends(get_db),
                         principal: Principal = Depends(require_role("admin"))):
    row = db.conn.execute("SELECT * FROM api_keys WHERE key_id=?", (key_id,)).fetchone()
    if not row:
        raise Problem(404, f"No API key {key_id}.", code="api_key_not_found")
    if row["revoked_at"] is None:
        db.conn.execute("UPDATE api_keys SET revoked_at=? WHERE key_id=?", (db.clock(), key_id))
        db.commit()
        db.add_audit_log(principal.username, "api_key.revoke", key_id, {"name": row["name"]})
    return None


@router.get("/audit-log")
async def list_audit_log(limit: int = 50, cursor: str | None = None,
                         actor: str | None = None, action: str | None = None,
                         db: InventoryDB = Depends(get_db),
                         principal: Principal = Depends(require_role("admin"))):
    limit = min(max(limit, 1), 200)
    before = decode_int(cursor, "auditlog")
    rows = db.list_audit_log(actor=actor, action=action, before_id=before, limit=limit + 1)
    page = rows[:limit]
    nxt = encode_cursor("auditlog", page[-1]["id"]) if len(rows) > limit and page else None
    return {"items": [_log(r) for r in page], "next_cursor": nxt}


@router.put("/integrations/slack", status_code=204)
async def set_slack_webhook(body: dict = Body(...), db: InventoryDB = Depends(get_db),
                            principal: Principal = Depends(require_role("admin"))):
    url = body.get("webhook_url")
    if url is not None and not (isinstance(url, str) and url.startswith(("http://", "https://"))):
        raise Problem(422, "webhook_url must be an http(s) URL or null.", code="validation_error")
    db.set_setting("slack_webhook", url or None, principal.username)
    db.add_audit_log(principal.username, "integration.slack", "webhook",
                     {"configured": bool(url)})
    return None


@router.post("/integrations/slack/test")
async def test_slack(db: InventoryDB = Depends(get_db),
                     principal: Principal = Depends(require_role("admin"))):
    url = db.get_setting("slack_webhook")
    if not url:
        return {"ok": False, "detail": "No Slack webhook is configured."}
    payload = json.dumps({"text": "WareSight test message"}).encode()
    request = urllib.request.Request(url, data=payload,
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            ok = 200 <= response.status < 300
            return {"ok": ok, "detail": f"Slack returned HTTP {response.status}."}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "detail": f"Slack returned HTTP {exc.code}."}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "detail": f"Could not reach Slack: {exc}"}
