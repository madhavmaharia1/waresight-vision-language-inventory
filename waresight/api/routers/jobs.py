from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import Serializer

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("")
async def list_jobs(request: Request, limit: int = 50, cursor: str | None = None,
                    status: str | None = None, db: InventoryDB = Depends(get_db),
                    settings: dict = Depends(get_runtime_settings),
                    principal: Principal = Depends(require_role("viewer"))):
    limit = min(max(limit, 1), 200)
    ser = Serializer(db, settings)
    rows = [ser.job(r) for r in db.list_jobs(status=status, limit=500)]
    offset = decode_int(cursor, "job") or 0
    page = rows[offset:offset + limit]
    nxt = encode_cursor("job", offset + limit) if offset + limit < len(rows) else None
    return {"items": page, "next_cursor": nxt}


@router.get("/{job_id}")
async def get_job(job_id: str, db: InventoryDB = Depends(get_db),
                  settings: dict = Depends(get_runtime_settings),
                  principal: Principal = Depends(require_role("viewer"))):
    row = db.get_job(job_id)
    if not row:
        raise Problem(404, f"No job {job_id}.", code="job_not_found")
    return Serializer(db, settings).job(row)


@router.post("/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request, db: InventoryDB = Depends(get_db),
                     settings: dict = Depends(get_runtime_settings),
                     principal: Principal = Depends(require_role("operator"))):
    row = db.get_job(job_id)
    if not row:
        raise Problem(404, f"No job {job_id}.", code="job_not_found")
    if row["status"] in {"queued", "running"}:
        db.update_job(job_id, status="cancelled", finished=True)
        db.add_audit_log(principal.username, "job.cancel", job_id, {})
        row = db.get_job(job_id)
        request.app.state.hub.publish("job.completed",
                                      {"job": Serializer(db, settings).job(row)})
    return Serializer(db, settings).job(row)
