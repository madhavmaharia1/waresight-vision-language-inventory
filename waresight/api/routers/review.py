from __future__ import annotations

import json
import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ...db import InventoryDB
from ...tracker import SlotTracker
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import Serializer

router = APIRouter(prefix="/review", tags=["review"])


class SlotEdit(BaseModel):
    occupied: bool
    load_state: Literal["loaded", "partial", "empty_pallet"] | None = None
    sku: str | None = None
    label_text: str | None = None
    damage: list[str] = []


class ResolveRequest(BaseModel):
    decision: Literal["accept", "reject", "edit"]
    edits: SlotEdit | None = None
    note: str | None = Field(default=None, max_length=500)


class BulkResolve(BaseModel):
    obs_ids: list[int] = Field(min_length=1, max_length=100)
    decision: Literal["accept", "reject"]
    note: str | None = None


def _signature(reading: dict) -> dict:
    pallets = reading.get("pallets") or []
    if not pallets:
        return {"occupied": False, "load_state": None, "sku": None, "label_text": None, "damage": []}
    p = pallets[0]
    return {"occupied": True, "load_state": p.get("load_state"), "sku": p.get("sku"),
            "label_text": p.get("label_text"), "damage": p.get("damage") or []}


def _resolve(db: InventoryDB, settings: dict, obs_id: int, decision: str,
             edits: SlotEdit | None, note: str | None, actor: str) -> dict:
    obs = db.get_observation(obs_id)
    if not obs:
        raise Problem(404, f"No observation {obs_id}.", code="observation_not_found")
    if obs["status"] != "review" or db.get_review_resolution(obs_id):
        raise Problem(409, "This review item was already resolved.", code="already_resolved")
    if decision == "edit" and edits is None:
        raise Problem(422, "An edit decision needs an edits object.", code="validation_error")
    edits_json = edits.model_dump() if edits is not None else None
    tracker = SlotTracker(db, settings["commit_streak"], settings["min_confidence"])
    try:
        db.conn.execute(
            "INSERT INTO review_resolutions(obs_id,decision,edits_json,note,resolved_by,resolved_at) "
            "VALUES (?,?,?,?,?,?)",
            (obs_id, decision, json.dumps(edits_json) if edits_json else None, note,
             actor, db.clock()))
        if decision == "accept":
            sig = _signature(json.loads(obs["reading_json"]))
            tracker.force_commit(obs["slot_id"], sig, obs_id, actor)
        elif decision == "edit":
            tracker.force_commit(obs["slot_id"], edits_json, obs_id, actor)
            db.add_event(obs["slot_id"], "MANUAL_OVERRIDE", "warn",
                         {"obs_id": obs_id, "by": actor, "state": edits_json}, obs_id)
        db.add_event(obs["slot_id"], "REVIEW_RESOLVED", "info",
                     {"obs_id": obs_id, "decision": decision, "resolved_by": actor}, obs_id)
        db.add_audit_log(actor, "review.resolve", str(obs_id),
                         {"decision": decision, "slot_id": obs["slot_id"], "note": note})
        db.commit()
    except sqlite3.IntegrityError:
        db.conn.rollback()
        raise Problem(409, "This review item was already resolved.", code="already_resolved")
    except Problem:
        db.conn.rollback()
        raise
    resolution = db.get_review_resolution(obs_id)
    return {"obs_id": obs_id, "decision": decision, "edits": resolution["edits"],
            "note": note, "resolved_by": actor,
            "resolved_at": resolution["resolved_at"]}


@router.get("")
async def list_review(request: Request, limit: int = 50, cursor: str | None = None,
                      zone_id: str | None = None, reason_contains: str | None = None,
                      db: InventoryDB = Depends(get_db),
                      settings: dict = Depends(get_runtime_settings),
                      principal: Principal = Depends(require_role("viewer"))):
    limit = min(max(limit, 1), 200)
    before = decode_int(cursor, "review")
    q = """SELECT o.* FROM observations o LEFT JOIN review_resolutions r USING(obs_id)
           WHERE o.status='review' AND r.obs_id IS NULL"""
    args: list = []
    if before is not None:
        q += " AND o.obs_id<?"; args.append(before)
    if reason_contains:
        q += " AND o.review_reason LIKE ?"; args.append(f"%{reason_contains}%")
    q += " ORDER BY o.obs_id DESC LIMIT ?"; args.append(limit + 1)
    rows = [dict(r) for r in db.conn.execute(q, args)]
    ser = Serializer(db, settings)
    items = [ser.review(r) for r in rows]
    if zone_id:
        items = [i for i in items if i["zone_id"] == zone_id]
    page = items[:limit]
    nxt = encode_cursor("review", page[-1]["obs_id"]) if len(items) > limit else None
    return {"items": page, "next_cursor": nxt}


@router.get("/{obs_id}")
async def get_review_item(obs_id: str, db: InventoryDB = Depends(get_db),
                          settings: dict = Depends(get_runtime_settings),
                          principal: Principal = Depends(require_role("viewer"))):
    try:
        oid = int(obs_id)
    except ValueError:
        raise Problem(404, f"No review item {obs_id}.", code="review_not_found")
    row = db.get_observation(oid)
    if not row:
        raise Problem(404, f"No review item {obs_id}.", code="review_not_found")
    return Serializer(db, settings).review(row)


@router.post("/bulk-resolve")
async def bulk_resolve_review(body: BulkResolve, request: Request,
                              db: InventoryDB = Depends(get_db),
                              settings: dict = Depends(get_runtime_settings),
                              principal: Principal = Depends(require_role("reviewer"))):
    resolved, failed = [], []
    for oid in body.obs_ids:
        try:
            _resolve(db, settings, oid, body.decision, None, body.note, principal.username)
            resolved.append(oid)
        except Problem as exc:
            failed.append({"obs_id": oid, "error": exc.detail})
    if resolved:
        request.app.state.hub.publish("review.resolved",
                                      {"obs_ids": resolved, "decision": body.decision,
                                       "resolved_by": principal.username})
    return {"resolved": resolved, "failed": failed}


@router.post("/{obs_id}/resolve")
async def resolve_review_item(obs_id: str, body: ResolveRequest, request: Request,
                              db: InventoryDB = Depends(get_db),
                              settings: dict = Depends(get_runtime_settings),
                              principal: Principal = Depends(require_role("reviewer"))):
    try:
        oid = int(obs_id)
    except ValueError:
        raise Problem(404, f"No review item {obs_id}.", code="review_not_found")
    result = _resolve(db, settings, oid, body.decision, body.edits, body.note, principal.username)
    hub = request.app.state.hub
    hub.publish("review.resolved", {"obs_id": oid, "decision": body.decision,
                                    "resolved_by": principal.username})
    slot = Serializer(db, settings).slot(db.get_observation(oid)["slot_id"])
    hub.publish("slot.updated", {"slot": slot})
    return result
