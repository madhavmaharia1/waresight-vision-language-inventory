from __future__ import annotations

import io
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field

from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings
from ..job_service import start_frame_job
from ..problems import Problem
from ..serializers import Serializer

router = APIRouter(prefix="/cameras", tags=["cameras"])
MAX_UPLOAD_MB = 15


class CameraUpdate(BaseModel):
    zone_id: str | None = None
    description: str | None = None
    source_type: Literal["upload", "http_poll", "rtsp"] | None = None
    source_url: str | None = None
    poll_interval_s: int | None = None


class Roi(BaseModel):
    x0: float = Field(ge=0, le=1)
    y0: float = Field(ge=0, le=1)
    x1: float = Field(ge=0, le=1)
    y1: float = Field(ge=0, le=1)


class RoiSlot(BaseModel):
    slot_id: str
    roi: Roi
    grid_row: int | None = None
    grid_col: int | None = None
    aisle: str | None = None
    bay: int | None = None
    level: int | None = None
    expected_sku: str | None = None


class RoiReplace(BaseModel):
    slots: list[RoiSlot]


@router.get("")
async def list_cameras(db: InventoryDB = Depends(get_db),
                       settings: dict = Depends(get_runtime_settings),
                       principal: Principal = Depends(require_role("viewer"))):
    ser = Serializer(db, settings)
    return [ser.camera(c["camera_id"]) for c in db.list_cameras()]


@router.get("/{camera_id}")
async def get_camera(camera_id: str, db: InventoryDB = Depends(get_db),
                     settings: dict = Depends(get_runtime_settings),
                     principal: Principal = Depends(require_role("viewer"))):
    ser = Serializer(db, settings)
    camera = ser.camera(camera_id)
    if not camera:
        raise Problem(404, f"No camera with id {camera_id}", code="camera_not_found")
    rows = db.conn.execute(
        "SELECT slot_id FROM slots WHERE camera_id=? ORDER BY grid_row, grid_col, slot_id",
        (camera_id,)).fetchall()
    return {"camera": camera, "slots": [ser.slot(r[0]) for r in rows]}


@router.put("/{camera_id}")
async def update_camera(camera_id: str, body: CameraUpdate, request: Request,
                        db: InventoryDB = Depends(get_db),
                        settings: dict = Depends(get_runtime_settings),
                        principal: Principal = Depends(require_role("admin"))):
    if not db.get_camera(camera_id):
        raise Problem(404, f"No camera with id {camera_id}", code="camera_not_found")
    if body.zone_id is not None and not db.get_zone(body.zone_id):
        raise Problem(404, f"No zone with id {body.zone_id}", code="zone_not_found")
    db.update_camera(camera_id, **body.model_dump(exclude_unset=True))
    db.add_audit_log(principal.username, "camera.update", camera_id, body.model_dump(exclude_unset=True))
    return Serializer(db, settings).camera(camera_id)


@router.get("/{camera_id}/frame")
async def get_latest_frame(camera_id: str, request: Request, w: int | None = None,
                           db: InventoryDB = Depends(get_db),
                           principal: Principal = Depends(require_role("viewer"))):
    if not db.get_camera(camera_id):
        raise Problem(404, f"No camera with id {camera_id}", code="camera_not_found")
    frame = db.latest_frame(camera_id)
    if not frame:
        raise Problem(404, "No frame has been stored for this camera.", code="frame_not_found")
    if w is not None and not 64 <= w <= 2048:
        raise Problem(422, "w must be between 64 and 2048.", code="validation_error")
    return request.app.state.media.image_response(frame["path"], request, w)


@router.post("/{camera_id}/frames", status_code=202)
async def upload_frame(camera_id: str, request: Request,
                       file: UploadFile = File(...),
                       simulated: bool = Form(False),
                       idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
                       db: InventoryDB = Depends(get_db),
                       settings: dict = Depends(get_runtime_settings),
                       principal: Principal = Depends(require_role("operator"))):
    state = request.app.state
    allowed, retry = state.rate.allow(principal.user_id)
    if not allowed:
        from fastapi.responses import JSONResponse
        from ..problems import problem_payload
        return JSONResponse(problem_payload(429, "Too many ingest requests.", code="rate_limited"),
                            status_code=429, media_type="application/problem+json",
                            headers={"Retry-After": str(int(retry) + 1)})
    if not db.get_camera(camera_id):
        raise Problem(404, f"No camera with id {camera_id}", code="camera_not_found")
    if idempotency_key and idempotency_key in state.idempotency:
        job = db.get_job(state.idempotency[idempotency_key])
        if job:
            return Serializer(db, settings).job(job)

    data = await file.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise Problem(413, f"Upload is larger than {MAX_UPLOAD_MB} MB.", code="upload_too_large")
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
    except (UnidentifiedImageError, OSError):
        raise Problem(415, "The uploaded file is not a valid image.", code="unsupported_media_type")

    rel, width, height = state.media.save_frame(data, camera_id)
    frame_id = db.add_frame(camera_id, rel, width, height, source="upload", simulated=simulated)
    job_id = f"job-{uuid.uuid4().hex[:8]}"
    total = len(db.slots_for_camera(camera_id))
    db.add_job(job_id, "ingest_frame", camera_id, "queued", principal.username,
               {"progress": {"done": 0, "total": total}, "outcomes": [], "frame_id": frame_id})
    if idempotency_key:
        state.idempotency[idempotency_key] = job_id
    db.add_audit_log(principal.username, "frame.upload", camera_id,
                     {"job_id": job_id, "frame_id": frame_id, "simulated": simulated})
    start_frame_job(request.app, job_id, camera_id, data, rel, frame_id, simulated)
    job = db.get_job(job_id)
    return Serializer(db, settings).job(job)


@router.put("/{camera_id}/rois")
async def replace_camera_rois(camera_id: str, body: RoiReplace, request: Request,
                              if_match: str | None = Header(default=None, alias="If-Match"),
                              db: InventoryDB = Depends(get_db),
                              settings: dict = Depends(get_runtime_settings),
                              principal: Principal = Depends(require_role("admin"))):
    ser = Serializer(db, settings)
    camera = ser.camera(camera_id)
    if not camera:
        raise Problem(404, f"No camera with id {camera_id}", code="camera_not_found")
    if not if_match or if_match != camera["rois_etag"]:
        raise Problem(412, "The camera regions changed since you loaded them.", code="rois_stale")
    for item in body.slots:
        if item.roi.x1 <= item.roi.x0 or item.roi.y1 <= item.roi.y0:
            raise Problem(422, "ROI x1/y1 must be greater than x0/y0.", code="validation_error")
        if not db.conn.execute("SELECT 1 FROM slots WHERE slot_id=? AND camera_id=?",
                               (item.slot_id, camera_id)).fetchone():
            raise Problem(404, f"No slot {item.slot_id} on camera {camera_id}.", code="slot_not_found")
    for item in body.slots:
        db.conn.execute(
            """UPDATE slots SET roi_x0=?, roi_y0=?, roi_x1=?, roi_y1=?,
                 grid_row=COALESCE(?,grid_row), grid_col=COALESCE(?,grid_col),
                 aisle=COALESCE(?,aisle), bay=COALESCE(?,bay), level=COALESCE(?,level),
                 expected_sku=COALESCE(?,expected_sku) WHERE slot_id=?""",
            (item.roi.x0, item.roi.y0, item.roi.x1, item.roi.y1, item.grid_row, item.grid_col,
             item.aisle, item.bay, item.level, item.expected_sku, item.slot_id))
    db.commit()
    db.add_audit_log(principal.username, "camera.rois", camera_id,
                     {"slots": [s.slot_id for s in body.slots]})
    request.app.state.hub.publish("config.changed", {"keys": ["rois"], "settings": settings})
    new_ser = Serializer(db, settings)
    rows = db.conn.execute(
        "SELECT slot_id FROM slots WHERE camera_id=? ORDER BY grid_row, grid_col, slot_id",
        (camera_id,)).fetchall()
    return {"slots": [new_ser.slot(r[0]) for r in rows],
            "rois_etag": new_ser.camera(camera_id)["rois_etag"]}
