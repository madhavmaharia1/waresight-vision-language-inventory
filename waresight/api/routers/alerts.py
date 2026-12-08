"""Alert rules, delivery attempts and the in-app notification inbox."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Body, Depends

from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import iso

router = APIRouter(tags=["alerts"])

_ROLES = {"viewer", "operator", "reviewer", "admin"}
_EVENT_TYPES = {"BASELINE", "PALLET_PLACED", "PALLET_REMOVED", "SKU_CHANGED", "LOAD_STATE_CHANGED",
                "DAMAGE_FLAGGED", "WRONG_LOCATION", "NEEDS_REVIEW", "READ_FAILED",
                "REVIEW_RESOLVED", "MANUAL_OVERRIDE"}
_SEVERITIES = {"info", "warn", "error", "critical"}
_CHANNELS = {"in_app", "slack"}


def _rule(row: dict) -> dict:
    return {
        "rule_id": row["rule_id"], "name": row["name"], "enabled": bool(row["enabled"]),
        "match": json.loads(row["match_json"] or "{}"),
        "channels": json.loads(row["channels_json"] or "[]"),
        "cooldown_s": row["cooldown_s"],
    }


def _delivery(row: dict) -> dict:
    return {
        "delivery_id": row["delivery_id"], "rule_id": row["rule_id"],
        "event_id": row["event_id"], "channel": row["channel"],
        "status": row["status"], "detail": row["detail"], "ts": iso(row["ts"]),
    }


def _notification(db: InventoryDB, row: dict) -> dict:
    link = None
    if row.get("event_id"):
        event = db.get_event(row["event_id"])
        if event:
            link = f"/slots/{event['slot_id']}"
    return {
        "notif_id": row["notif_id"], "event_id": row["event_id"], "title": row["title"],
        "body": row["body"], "severity": row["severity"], "created_at": iso(row["created_at"]),
        "read_at": iso(row.get("read_at")), "link": link,
    }


def _validate_rule(body: dict[str, Any]) -> dict[str, Any]:
    name = str(body.get("name") or "").strip()
    if not name:
        raise Problem(422, "Alert rules need a name.", code="validation_error")
    match = body.get("match") or {}
    if not isinstance(match, dict):
        raise Problem(422, "match must be an object.", code="validation_error")
    event_types = match.get("event_types") or []
    severities = match.get("severities") or []
    if any(str(t) not in _EVENT_TYPES for t in event_types):
        raise Problem(422, "Unknown event type in the rule.", code="validation_error")
    if any(str(s) not in _SEVERITIES for s in severities):
        raise Problem(422, "Unknown severity in the rule.", code="validation_error")
    channels = body.get("channels") or []
    if not channels or any(str(c) not in _CHANNELS for c in channels):
        raise Problem(422, "channels must contain in_app and/or slack.", code="validation_error")
    try:
        cooldown = int(body.get("cooldown_s", 300))
    except (TypeError, ValueError):
        raise Problem(422, "cooldown_s must be an integer.", code="validation_error")
    if cooldown < 0:
        raise Problem(422, "cooldown_s must be non-negative.", code="validation_error")
    return {
        "name": name,
        "enabled": bool(body.get("enabled", True)),
        "match": {
            "event_types": [str(t) for t in event_types],
            "severities": [str(s) for s in severities],
            "zone_ids": [str(z) for z in (match.get("zone_ids") or [])],
            "skus": [str(s) for s in (match.get("skus") or [])],
        },
        "channels": [str(c) for c in channels],
        "cooldown_s": cooldown,
    }


@router.get("/alert-rules")
async def list_alert_rules(db: InventoryDB = Depends(get_db),
                           principal: Principal = Depends(require_role("viewer"))):
    rows = db.conn.execute("SELECT * FROM alert_rules ORDER BY rule_id").fetchall()
    return [_rule(dict(r)) for r in rows]


@router.post("/alert-rules", status_code=201)
async def create_alert_rule(body: dict = Body(...), db: InventoryDB = Depends(get_db),
                            principal: Principal = Depends(require_role("admin"))):
    data = _validate_rule(body)
    rule_id = f"rule-{db.conn.execute('SELECT COUNT(*) FROM alert_rules').fetchone()[0] + 1}"
    while db.conn.execute("SELECT 1 FROM alert_rules WHERE rule_id=?", (rule_id,)).fetchone():
        rule_id += "x"
    now = db.clock()
    db.conn.execute(
        """INSERT INTO alert_rules(rule_id,name,enabled,match_json,channels_json,cooldown_s,
             created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)""",
        (rule_id, data["name"], int(data["enabled"]), json.dumps(data["match"]),
         json.dumps(data["channels"]), data["cooldown_s"], now, now))
    db.commit()
    db.add_audit_log(principal.username, "alert_rule.create", rule_id, {"name": data["name"]})
    row = db.conn.execute("SELECT * FROM alert_rules WHERE rule_id=?", (rule_id,)).fetchone()
    return _rule(dict(row))


@router.put("/alert-rules/{rule_id}")
async def update_alert_rule(rule_id: str, body: dict = Body(...),
                            db: InventoryDB = Depends(get_db),
                            principal: Principal = Depends(require_role("admin"))):
    row = db.conn.execute("SELECT * FROM alert_rules WHERE rule_id=?", (rule_id,)).fetchone()
    if not row:
        raise Problem(404, f"No alert rule {rule_id}.", code="rule_not_found")
    data = _validate_rule(body)
    db.conn.execute(
        """UPDATE alert_rules SET name=?,enabled=?,match_json=?,channels_json=?,cooldown_s=?,
             updated_at=? WHERE rule_id=?""",
        (data["name"], int(data["enabled"]), json.dumps(data["match"]),
         json.dumps(data["channels"]), data["cooldown_s"], db.clock(), rule_id))
    db.commit()
    db.add_audit_log(principal.username, "alert_rule.update", rule_id,
                     {"enabled": data["enabled"], "channels": data["channels"]})
    row = db.conn.execute("SELECT * FROM alert_rules WHERE rule_id=?", (rule_id,)).fetchone()
    return _rule(dict(row))


@router.delete("/alert-rules/{rule_id}", status_code=204)
async def delete_alert_rule(rule_id: str, db: InventoryDB = Depends(get_db),
                            principal: Principal = Depends(require_role("admin"))):
    row = db.conn.execute("SELECT * FROM alert_rules WHERE rule_id=?", (rule_id,)).fetchone()
    if not row:
        raise Problem(404, f"No alert rule {rule_id}.", code="rule_not_found")
    db.conn.execute("DELETE FROM alert_rules WHERE rule_id=?", (rule_id,))
    db.commit()
    db.add_audit_log(principal.username, "alert_rule.delete", rule_id, {"name": row["name"]})
    return None


@router.get("/alert-deliveries")
async def list_alert_deliveries(limit: int = 50, cursor: str | None = None,
                                db: InventoryDB = Depends(get_db),
                                principal: Principal = Depends(require_role("viewer"))):
    limit = min(max(limit, 1), 200)
    before = decode_int(cursor, "delivery")
    q, args = "SELECT * FROM alert_deliveries WHERE 1=1", []
    if before is not None:
        q += " AND delivery_id<?"; args.append(before)
    q += " ORDER BY delivery_id DESC LIMIT ?"; args.append(limit + 1)
    rows = [dict(r) for r in db.conn.execute(q, args)]
    page = rows[:limit]
    nxt = encode_cursor("delivery", page[-1]["delivery_id"]) if len(rows) > limit and page else None
    return {"items": [_delivery(r) for r in page], "next_cursor": nxt}


@router.get("/notifications")
async def list_notifications(limit: int = 50, cursor: str | None = None,
                             unread: bool | None = None,
                             db: InventoryDB = Depends(get_db),
                             principal: Principal = Depends(require_role("viewer"))):
    limit = min(max(limit, 1), 200)
    before = decode_int(cursor, "notification")
    q, args = "SELECT * FROM notifications WHERE 1=1", []
    if unread:
        q += " AND read_at IS NULL"
    if before is not None:
        q += " AND notif_id<?"; args.append(before)
    q += " ORDER BY notif_id DESC LIMIT ?"; args.append(limit + 1)
    rows = [dict(r) for r in db.conn.execute(q, args)]
    page = rows[:limit]
    nxt = encode_cursor("notification", page[-1]["notif_id"]) if len(rows) > limit and page else None
    return {"items": [_notification(db, r) for r in page], "next_cursor": nxt}


@router.post("/notifications/read", status_code=204)
async def mark_notifications_read(body: dict = Body(default_factory=dict),
                                  db: InventoryDB = Depends(get_db),
                                  principal: Principal = Depends(require_role("viewer"))):
    now = db.clock()
    if body.get("all"):
        db.conn.execute("UPDATE notifications SET read_at=? WHERE read_at IS NULL", (now,))
    else:
        ids = body.get("notif_ids") or []
        if not isinstance(ids, list):
            raise Problem(422, "notif_ids must be an array.", code="validation_error")
        clean = []
        for value in ids:
            try:
                clean.append(int(value))
            except (TypeError, ValueError):
                continue
        if clean:
            marks = ",".join("?" for _ in clean)
            db.conn.execute(
                f"UPDATE notifications SET read_at=? WHERE notif_id IN ({marks}) AND read_at IS NULL",
                (now, *clean))
    db.commit()
    return None
