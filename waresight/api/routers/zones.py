from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings
from ..job_service import start_frame_job
from ..problems import Problem
from ..serializers import Serializer

router = APIRouter(prefix="/zones", tags=["zones"])


class ZoneCreate(BaseModel):
    zone_id: str
    name: str
    description: str = ""
    grid_rows: int = Field(ge=1, le=6)
    grid_cols: int = Field(ge=1, le=6)


class ZoneUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    grid_rows: int | None = Field(default=None, ge=1, le=6)
    grid_cols: int | None = Field(default=None, ge=1, le=6)


def _ser(db, settings) -> Serializer:
    return Serializer(db, settings)


@router.get("")
async def list_zones(request: Request, db: InventoryDB = Depends(get_db),
                     settings: dict = Depends(get_runtime_settings),
                     principal: Principal = Depends(require_role("viewer"))):
    ser = _ser(db, settings)
    return [ser.zone(z["zone_id"]) for z in db.list_zones()]


@router.get("/{zone_id}")
async def get_zone(zone_id: str, db: InventoryDB = Depends(get_db),
                   settings: dict = Depends(get_runtime_settings),
                   principal: Principal = Depends(require_role("viewer"))):
    detail = _ser(db, settings).zone_detail(zone_id)
    if not detail:
        raise Problem(404, f"No zone with id {zone_id}", code="zone_not_found")
    return detail


@router.post("", status_code=201)
async def create_zone(body: ZoneCreate, request: Request, db: InventoryDB = Depends(get_db),
                      settings: dict = Depends(get_runtime_settings),
                      principal: Principal = Depends(require_role("admin"))):
    if db.get_zone(body.zone_id):
        raise Problem(409, f"Zone {body.zone_id} already exists.", code="zone_exists")
    db.add_zone(body.zone_id, body.name, body.description, body.grid_rows, body.grid_cols)
    db.add_audit_log(principal.username, "zone.create", body.zone_id, body.model_dump())
    return _ser(db, settings).zone(body.zone_id)


@router.put("/{zone_id}")
async def update_zone(zone_id: str, body: ZoneUpdate, request: Request,
                      db: InventoryDB = Depends(get_db),
                      settings: dict = Depends(get_runtime_settings),
                      principal: Principal = Depends(require_role("admin"))):
    if not db.get_zone(zone_id):
        raise Problem(404, f"No zone with id {zone_id}", code="zone_not_found")
    db.update_zone(zone_id, **body.model_dump(exclude_none=True))
    db.add_audit_log(principal.username, "zone.update", zone_id, body.model_dump(exclude_none=True))
    request.app.state.hub.publish("config.changed", {"keys": ["zone"], "settings": settings})
    return _ser(db, settings).zone(zone_id)


@router.delete("/{zone_id}", status_code=204)
async def delete_zone(zone_id: str, db: InventoryDB = Depends(get_db),
                      principal: Principal = Depends(require_role("admin"))):
    if not db.get_zone(zone_id):
        raise Problem(404, f"No zone with id {zone_id}", code="zone_not_found")
    if not db.delete_zone(zone_id):
        raise Problem(409, "Zone still has slots; remove them first.", code="zone_not_empty")
    db.add_audit_log(principal.username, "zone.delete", zone_id, {})


@router.post("/{zone_id}/reread", status_code=202)
async def reread_zone(zone_id: str, request: Request, db: InventoryDB = Depends(get_db),
                      settings: dict = Depends(get_runtime_settings),
                      principal: Principal = Depends(require_role("operator"))):
    if not db.get_zone(zone_id):
        raise Problem(404, f"No zone with id {zone_id}", code="zone_not_found")
    cams = [r[0] for r in db.conn.execute(
        "SELECT camera_id FROM cameras WHERE zone_id=? ORDER BY camera_id", (zone_id,))]
    job = None
    for cam in cams:
        frame = db.latest_frame(cam)
        if not frame:
            continue
        job_id = f"job-{uuid.uuid4().hex[:8]}"
        total = db.conn.execute("SELECT COUNT(*) FROM slots WHERE camera_id=?", (cam,)).fetchone()[0]
        db.add_job(job_id, "reread_zone", cam, "queued", principal.username,
                   {"progress": {"done": 0, "total": total}, "outcomes": [],
                    "frame_id": frame["frame_id"]})
        path = request.app.state.media.resolve(frame["path"])
        start_frame_job(request.app, job_id, cam, path.read_bytes(), frame["path"],
                        frame["frame_id"], bool(frame["simulated"]))
        job = job or db.get_job(job_id)
    if not job:
        raise Problem(404, "No stored frame for this zone yet.", code="frame_not_found")
    db.add_audit_log(principal.username, "zone.reread", zone_id, {})
    return _ser(db, settings).job(job)
