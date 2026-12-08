"""Ledger audits, pilot KPIs and locate trials."""
from __future__ import annotations

import json
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Body, Depends, Query

from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import Serializer, iso

router = APIRouter(tags=["audit"])


def _ledger(db: InventoryDB, settings: dict, slot_id: str) -> dict:
    state = Serializer(db, settings).state(slot_id)
    return {
        "occupied": state["status"] == "occupied",
        "load_state": state["load_state"],
        "sku": state["sku"],
        "label_text": state["label_text"],
        "damage": list(state["damage"] or []),
    }


def _entry(row: dict) -> dict:
    truth = json.loads(row["truth_json"]) if row["truth_json"] else None
    return {
        "slot_id": row["slot_id"],
        "ledger": json.loads(row["ledger_json"] or "{}"),
        "truth": truth,
        "match": None if row["match"] is None else bool(row["match"]),
        "checked_by": row["checked_by"],
        "checked_at": iso(row["checked_at"]),
    }


def _audit_json(db: InventoryDB, row: dict, *, include_entries: bool = True) -> dict:
    entries = [dict(r) for r in db.conn.execute(
        "SELECT * FROM audit_entries WHERE audit_id=? ORDER BY slot_id", (row["audit_id"],))]
    checked = sum(1 for e in entries if e["truth_json"])
    matches = sum(1 for e in entries if e["match"] == 1)
    out = {
        "audit_id": row["audit_id"], "name": row["name"], "created_at": iso(row["created_at"]),
        "sample_size": row["sample_size"], "status": row["status"],
        "checked": checked, "matches": matches,
    }
    if include_entries:
        out["entries"] = [_entry(e) for e in entries]
    return out


def _same(ledger: dict, truth: dict) -> bool:
    def norm(value: Any) -> Any:
        return None if value in (None, "") else value

    return (
        bool(ledger.get("occupied")) == bool(truth.get("occupied"))
        and norm(ledger.get("load_state")) == norm(truth.get("load_state"))
        and norm(str(ledger.get("sku") or "").upper()) == norm(str(truth.get("sku") or "").upper())
        and norm(ledger.get("label_text")) == norm(truth.get("label_text"))
        and sorted(ledger.get("damage") or []) == sorted(truth.get("damage") or [])
    )


@router.get("/audits")
async def list_audits(limit: int = 50, cursor: str | None = None,
                      db: InventoryDB = Depends(get_db),
                      principal: Principal = Depends(require_role("viewer"))):
    limit = min(max(limit, 1), 200)
    offset = decode_int(cursor, "audit") or 0
    rows = [dict(r) for r in db.conn.execute(
        "SELECT * FROM audits ORDER BY created_at DESC, audit_id LIMIT ? OFFSET ?",
        (limit + 1, offset))]
    page = rows[:limit]
    nxt = encode_cursor("audit", offset + limit) if len(rows) > limit else None
    return {"items": [_audit_json(db, r, include_entries=False) for r in page],
            "next_cursor": nxt}


@router.post("/audits", status_code=201)
async def create_audit(body: dict = Body(...), db: InventoryDB = Depends(get_db),
                       settings: dict = Depends(get_runtime_settings),
                       principal: Principal = Depends(require_role("operator"))):
    name = str(body.get("name") or "").strip()
    if not name:
        raise Problem(422, "Give the audit a name.", code="validation_error")
    try:
        sample_size = int(body.get("sample_size") or 0)
    except (TypeError, ValueError):
        raise Problem(422, "sample_size must be an integer.", code="validation_error")
    sample_size = min(max(sample_size, 1), 200)
    zone_id = body.get("zone_id")

    q = "SELECT s.slot_id FROM slots s JOIN cameras c USING(camera_id)"
    args: list[Any] = []
    if zone_id:
        q += " WHERE c.zone_id=?"
        args.append(zone_id)
    q += " ORDER BY RANDOM() LIMIT ?"
    args.append(sample_size)
    slot_ids = [r[0] for r in db.conn.execute(q, args)]
    if not slot_ids:
        raise Problem(409, "There are no slots to audit.", code="no_slots")

    audit_id = f"aud-{db.conn.execute('SELECT COUNT(*) FROM audits').fetchone()[0] + 1}"
    while db.conn.execute("SELECT 1 FROM audits WHERE audit_id=?", (audit_id,)).fetchone():
        audit_id += "x"
    now = db.clock()
    db.conn.execute(
        "INSERT INTO audits(audit_id,name,created_by,created_at,sample_size,status) VALUES (?,?,?,?,?,?)",
        (audit_id, name, principal.username, now, len(slot_ids), "open"))
    for slot_id in slot_ids:
        db.conn.execute(
            "INSERT INTO audit_entries(audit_id,slot_id,ledger_json) VALUES (?,?,?)",
            (audit_id, slot_id, json.dumps(_ledger(db, settings, slot_id))))
    db.commit()
    db.add_audit_log(principal.username, "audit.create", audit_id,
                     {"name": name, "sample_size": len(slot_ids), "zone_id": zone_id})
    row = db.conn.execute("SELECT * FROM audits WHERE audit_id=?", (audit_id,)).fetchone()
    return _audit_json(db, dict(row))


@router.get("/audits/{audit_id}")
async def get_audit(audit_id: str, db: InventoryDB = Depends(get_db),
                    principal: Principal = Depends(require_role("viewer"))):
    row = db.conn.execute("SELECT * FROM audits WHERE audit_id=?", (audit_id,)).fetchone()
    if not row:
        raise Problem(404, f"No audit {audit_id}.", code="audit_not_found")
    return _audit_json(db, dict(row))


@router.put("/audits/{audit_id}/entries/{slot_id}")
async def record_audit_entry(audit_id: str, slot_id: str, body: dict = Body(...),
                             db: InventoryDB = Depends(get_db),
                             principal: Principal = Depends(require_role("operator"))):
    audit = db.conn.execute("SELECT * FROM audits WHERE audit_id=?", (audit_id,)).fetchone()
    if not audit:
        raise Problem(404, f"No audit {audit_id}.", code="audit_not_found")
    if audit["status"] != "open":
        raise Problem(409, "This audit is closed.", code="audit_closed")
    row = db.conn.execute(
        "SELECT * FROM audit_entries WHERE audit_id=? AND slot_id=?", (audit_id, slot_id)).fetchone()
    if not row:
        raise Problem(404, f"{slot_id} is not in this audit sample.", code="entry_not_found")
    truth = body.get("truth")
    if not isinstance(truth, dict):
        raise Problem(422, "truth is required.", code="validation_error")
    clean = {
        "occupied": bool(truth.get("occupied")),
        "load_state": truth.get("load_state"),
        "sku": truth.get("sku"),
        "label_text": truth.get("label_text"),
        "damage": [str(d) for d in (truth.get("damage") or [])],
    }
    if not clean["occupied"]:
        clean["load_state"] = None
        clean["sku"] = None
        clean["label_text"] = None
        clean["damage"] = []
    ledger = json.loads(row["ledger_json"] or "{}")
    match = 1 if _same(ledger, clean) else 0
    db.conn.execute(
        """UPDATE audit_entries SET truth_json=?,match=?,checked_by=?,checked_at=?
           WHERE audit_id=? AND slot_id=?""",
        (json.dumps(clean), match, principal.username, db.clock(), audit_id, slot_id))
    db.commit()
    db.add_audit_log(principal.username, "audit.entry", f"{audit_id}/{slot_id}", {"match": bool(match)})
    updated = db.conn.execute(
        "SELECT * FROM audit_entries WHERE audit_id=? AND slot_id=?", (audit_id, slot_id)).fetchone()
    return _entry(dict(updated))


@router.post("/audits/{audit_id}/close")
async def close_audit(audit_id: str, db: InventoryDB = Depends(get_db),
                      principal: Principal = Depends(require_role("operator"))):
    row = db.conn.execute("SELECT * FROM audits WHERE audit_id=?", (audit_id,)).fetchone()
    if not row:
        raise Problem(404, f"No audit {audit_id}.", code="audit_not_found")
    if row["status"] == "closed":
        raise Problem(409, "This audit is already closed.", code="already_closed")
    db.conn.execute("UPDATE audits SET status='closed' WHERE audit_id=?", (audit_id,))
    db.commit()
    db.add_audit_log(principal.username, "audit.close", audit_id)
    row = db.conn.execute("SELECT * FROM audits WHERE audit_id=?", (audit_id,)).fetchone()
    return _audit_json(db, dict(row))


@router.post("/locate-trials", status_code=201)
async def record_locate_trial(body: dict = Body(...), db: InventoryDB = Depends(get_db),
                              principal: Principal = Depends(require_role("operator"))):
    method = str(body.get("method") or "")
    if method not in {"chat", "manual"}:
        raise Problem(422, "method must be chat or manual.", code="validation_error")
    try:
        seconds = float(body.get("seconds"))
    except (TypeError, ValueError):
        raise Problem(422, "seconds must be a number.", code="validation_error")
    if seconds < 0:
        raise Problem(422, "seconds must be non-negative.", code="validation_error")
    cur = db.conn.execute(
        "INSERT INTO locate_trials(sku,method,seconds,created_by,created_at) VALUES (?,?,?,?,?)",
        (body.get("sku"), method, seconds, principal.username, db.clock()))
    db.commit()
    return {"trial_id": cur.lastrowid, "sku": body.get("sku"), "method": method,
            "seconds": seconds, "created_by": principal.username, "created_at": db.clock()}


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 2) if values else None


@router.get("/kpis")
async def get_kpis(db: InventoryDB = Depends(get_db), settings: dict = Depends(get_runtime_settings),
                   principal: Principal = Depends(require_role("viewer"))):
    audits = [dict(r) for r in db.conn.execute(
        "SELECT * FROM audits ORDER BY created_at")]
    series = []
    total_checked = total_matches = 0
    for audit in audits:
        entries = [dict(r) for r in db.conn.execute(
            "SELECT * FROM audit_entries WHERE audit_id=?", (audit["audit_id"],))]
        checked = sum(1 for e in entries if e["truth_json"])
        matches = sum(1 for e in entries if e["match"] == 1)
        total_checked += checked
        total_matches += matches
        if checked:
            series.append({"t": iso(audit["created_at"]), "value": round(matches / checked, 4),
                           "audit_id": audit["audit_id"]})

    slots = db.conn.execute("SELECT COUNT(*) FROM slots").fetchone()[0]
    open_review = db.conn.execute(
        """SELECT COUNT(*) FROM observations o LEFT JOIN review_resolutions r USING(obs_id)
           WHERE o.status='review' AND r.obs_id IS NULL""").fetchone()[0]
    trials = [dict(r) for r in db.conn.execute("SELECT * FROM locate_trials")]
    chat = [float(t["seconds"]) for t in trials if t["method"] == "chat"]
    manual = [float(t["seconds"]) for t in trials if t["method"] == "manual"]
    wrong = db.conn.execute("SELECT COUNT(*) FROM events WHERE type='WRONG_LOCATION'").fetchone()[0]
    damage = db.conn.execute("SELECT COUNT(*) FROM events WHERE type='DAMAGE_FLAGGED'").fetchone()[0]

    return {
        "ledger_accuracy": {
            "current": round(total_matches / total_checked, 4) if total_checked else None,
            "audits": len(audits),
            "series": series,
        },
        "time_to_locate": {
            "chat_median_s": _median(chat),
            "manual_median_s": _median(manual),
            "n_chat": len(chat),
            "n_manual": len(manual),
        },
        "review_queue_rate": {
            "value": round(open_review / slots, 4) if slots else 0.0,
            "window_days": 7,
        },
        "alert_rejection_rate": {"value": None, "note": "No rejection feedback recorded yet."},
        "mis_slotted_found": wrong,
        "damage_flagged": damage,
        "baseline_note": "Values are computed from locally recorded audits; no pilot baseline is configured.",
    }
