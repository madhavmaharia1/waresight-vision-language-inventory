from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ...db import InventoryDB
from ...tracker import SlotTracker
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings
from ..job_service import start_frame_job
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import Serializer

router = APIRouter(tags=["slots"])


class SlotPatch(BaseModel):
    expected_sku: str | None = None
    capacity: int | None = Field(default=None, ge=1)


class SlotEdit(BaseModel):
    occupied: bool
    load_state: Literal["loaded", "partial", "empty_pallet"] | None = None
    sku: str | None = None
    label_text: str | None = None
    damage: list[str] = []


class OverrideRequest(BaseModel):
    state: SlotEdit
    reason: str = Field(min_length=3, max_length=500)


def _filter_slots(slots: list[dict], *, zone_id=None, aisle=None, status=None, sku=None,
                  flag=None, q=None) -> list[dict]:
    out = slots
    if zone_id:
        out = [s for s in out if s["zone_id"] == zone_id]
    if aisle:
        out = [s for s in out if s["aisle"] == aisle]
    if status:
        out = [s for s in out if s["state"]["status"] == status]
    if sku:
        out = [s for s in out if s["state"]["sku"] == sku.upper()]
    if flag:
        out = [s for s in out if s["flags"].get(flag)]
    if q:
        needle = q.lower()
        out = [s for s in out if needle in s["slot_id"].lower()
               or needle in (s["state"]["sku"] or "").lower()
               or needle in (s["state"]["label_text"] or "").lower()]
    return out


@router.get("/slots")
async def list_slots(request: Request, limit: int = 50, cursor: str | None = None,
                     zone_id: str | None = None, aisle: str | None = None,
                     status: str | None = None, sku: str | None = None,
                     flag: str | None = None, q: str | None = None,
                     db: InventoryDB = Depends(get_db),
                     settings: dict = Depends(get_runtime_settings),
                     principal: Principal = Depends(require_role("viewer"))):
    limit = min(max(limit, 1), 200)
    ser = Serializer(db, settings)
    slots = _filter_slots(ser.all_slots(), zone_id=zone_id, aisle=aisle, status=status,
                          sku=sku, flag=flag, q=q)
    offset = decode_int(cursor, "slot") or 0
    page = slots[offset:offset + limit]
    nxt = encode_cursor("slot", offset + limit) if offset + limit < len(slots) else None
    return {"items": page, "next_cursor": nxt}


@router.get("/slots/{slot_id}")
async def get_slot(slot_id: str, db: InventoryDB = Depends(get_db),
                   settings: dict = Depends(get_runtime_settings),
                   principal: Principal = Depends(require_role("viewer"))):
    slot = Serializer(db, settings).slot(slot_id)
    if not slot:
        raise Problem(404, f"No slot with id {slot_id}", code="slot_not_found")
    return slot


@router.patch("/slots/{slot_id}")
async def update_slot(slot_id: str, body: SlotPatch, request: Request,
                      db: InventoryDB = Depends(get_db),
                      settings: dict = Depends(get_runtime_settings),
                      principal: Principal = Depends(require_role("reviewer"))):
    if not db.get_slot(slot_id):
        raise Problem(404, f"No slot with id {slot_id}", code="slot_not_found")
    if body.expected_sku is not None and not db.sku_exists(body.expected_sku):
        raise Problem(422, f"SKU {body.expected_sku} is not in the master.", code="unknown_sku")
    if body.expected_sku is not None:
        db.conn.execute("UPDATE slots SET expected_sku=? WHERE slot_id=?",
                        (body.expected_sku.upper(), slot_id))
    if body.capacity is not None:
        db.conn.execute("UPDATE slots SET capacity=? WHERE slot_id=?", (body.capacity, slot_id))
    db.commit()
    db.add_audit_log(principal.username, "slot.update", slot_id, body.model_dump(exclude_unset=True))
    slot = Serializer(db, settings).slot(slot_id)
    request.app.state.hub.publish("slot.updated", {"slot": slot})
    return slot


@router.get("/slots/{slot_id}/observations")
async def list_slot_observations(slot_id: str, limit: int = 50, cursor: str | None = None,
                                 status: str | None = None,
                                 db: InventoryDB = Depends(get_db),
                                 settings: dict = Depends(get_runtime_settings),
                                 principal: Principal = Depends(require_role("viewer"))):
    if not db.get_slot(slot_id):
        raise Problem(404, f"No slot with id {slot_id}", code="slot_not_found")
    limit = min(max(limit, 1), 200)
    before = decode_int(cursor, "obs")
    rows = db.list_observations(slot_id, status, before, limit)
    ser = Serializer(db, settings)
    nxt = encode_cursor("obs", rows[-1]["obs_id"]) if len(rows) == limit else None
    return {"items": [ser.observation(r) for r in rows], "next_cursor": nxt}


@router.get("/slots/{slot_id}/events")
async def list_slot_events(slot_id: str, limit: int = 50, cursor: str | None = None,
                           db: InventoryDB = Depends(get_db),
                           settings: dict = Depends(get_runtime_settings),
                           principal: Principal = Depends(require_role("viewer"))):
    if not db.get_slot(slot_id):
        raise Problem(404, f"No slot with id {slot_id}", code="slot_not_found")
    limit = min(max(limit, 1), 200)
    before = decode_int(cursor, "event")
    rows = db.list_events(slot_id=slot_id, before_id=before, limit=limit)
    ser = Serializer(db, settings)
    nxt = encode_cursor("event", rows[-1]["event_id"]) if len(rows) == limit else None
    return {"items": [ser.event(r) for r in rows], "next_cursor": nxt}


@router.post("/slots/{slot_id}/override")
async def override_slot(slot_id: str, body: OverrideRequest, request: Request,
                        db: InventoryDB = Depends(get_db),
                        settings: dict = Depends(get_runtime_settings),
                        principal: Principal = Depends(require_role("reviewer"))):
    slot = db.get_slot(slot_id)
    if not slot:
        raise Problem(404, f"No slot with id {slot_id}", code="slot_not_found")
    tracker = SlotTracker(db, settings["commit_streak"], settings["min_confidence"])
    sig = body.state.model_dump()
    tracker.force_commit(slot_id, sig, None, principal.username)  # type: ignore[arg-type]
    db.add_event(slot_id, "MANUAL_OVERRIDE", "warn",
                 {"reason": body.reason, "by": principal.username, "state": sig})
    db.add_audit_log(principal.username, "slot.override", slot_id,
                     {"reason": body.reason, "state": sig})
    db.commit()
    ser = Serializer(db, settings)
    updated = ser.slot(slot_id)
    request.app.state.hub.publish("slot.updated", {"slot": updated})
    return updated


@router.post("/slots/{slot_id}/reread", status_code=202)
async def reread_slot(slot_id: str, request: Request, db: InventoryDB = Depends(get_db),
                      settings: dict = Depends(get_runtime_settings),
                      principal: Principal = Depends(require_role("operator"))):
    row = db.conn.execute("SELECT camera_id FROM slots WHERE slot_id=?", (slot_id,)).fetchone()
    if not row:
        raise Problem(404, f"No slot with id {slot_id}", code="slot_not_found")
    camera_id = row[0]
    frame = db.latest_frame(camera_id)
    if not frame:
        raise Problem(404, "No stored frame for this slot's camera yet.", code="frame_not_found")
    allowed, retry = request.app.state.rate.allow(principal.user_id)
    if not allowed:
        raise Problem(429, "Too many re-read requests.", code="rate_limited")
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    total = len(db.slots_for_camera(camera_id))
    db.add_job(job_id, "reread_slot", camera_id, "queued", principal.username,
               {"progress": {"done": 0, "total": total}, "outcomes": [],
                "frame_id": frame["frame_id"]})
    path = request.app.state.media.resolve(frame["path"])
    start_frame_job(request.app, job_id, camera_id, path.read_bytes(), frame["path"],
                    frame["frame_id"], bool(frame["simulated"]))
    db.add_audit_log(principal.username, "slot.reread", slot_id, {"job_id": job_id})
    return Serializer(db, settings).job(db.get_job(job_id))


@router.get("/observations/{obs_id}")
async def get_observation(obs_id: str, db: InventoryDB = Depends(get_db),
                          settings: dict = Depends(get_runtime_settings),
                          principal: Principal = Depends(require_role("viewer"))):
    try:
        oid = int(obs_id)
    except ValueError:
        raise Problem(404, f"No observation {obs_id}.", code="observation_not_found")
    row = db.get_observation(oid)
    if not row:
        raise Problem(404, f"No observation {obs_id}.", code="observation_not_found")
    return Serializer(db, settings).observation(row)


@router.get("/observations/{obs_id}/image")
async def get_observation_image(obs_id: str, request: Request, w: int | None = None,
                                db: InventoryDB = Depends(get_db),
                                principal: Principal = Depends(require_role("viewer"))):
    try:
        oid = int(obs_id)
    except ValueError:
        raise Problem(404, f"No observation {obs_id}.", code="observation_not_found")
    row = db.get_observation(oid)
    if not row:
        raise Problem(404, f"No observation {obs_id}.", code="observation_not_found")
    if w is not None and not 64 <= w <= 2048:
        raise Problem(422, "w must be between 64 and 2048.", code="validation_error")
    return request.app.state.media.image_response(row.get("crop_path"), request, w)


@router.get("/frames/{frame_id}/image")
async def get_frame_image(frame_id: str, request: Request, w: int | None = None,
                          db: InventoryDB = Depends(get_db),
                          principal: Principal = Depends(require_role("viewer"))):
    try:
        fid = int(frame_id)
    except ValueError:
        raise Problem(404, f"No frame {frame_id}.", code="frame_not_found")
    row = db.get_frame(fid)
    if not row:
        raise Problem(404, f"No frame {frame_id}.", code="frame_not_found")
    if w is not None and not 64 <= w <= 2048:
        raise Problem(422, "w must be between 64 and 2048.", code="validation_error")
    return request.app.state.media.image_response(row["path"], request, w)
