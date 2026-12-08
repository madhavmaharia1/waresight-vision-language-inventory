from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import Serializer, iso

router = APIRouter(tags=["events"])


def _filter(rows: list[dict], ser: Serializer, *, zone_id=None, sku=None,
            from_=None, to=None, simulated=None) -> list[dict]:
    out = []
    for row in rows:
        event = ser.event(row)
        if zone_id and event["zone_id"] != zone_id:
            continue
        if sku:
            detail = event["detail"] or {}
            values = {str(detail.get(k, "")).upper() for k in ("sku", "old", "new", "found", "expected")}
            if sku.upper() not in values:
                continue
        if from_ and (event["ts"] or "") < iso(from_):
            continue
        if to and (event["ts"] or "") > iso(to):
            continue
        if simulated is not None and event["simulated"] != simulated:
            continue
        out.append(event)
    return out


@router.get("/events")
async def list_events(request: Request, limit: int = 50, cursor: str | None = None,
                      type: str | None = None, severity: str | None = None,
                      zone_id: str | None = None, slot_id: str | None = None,
                      sku: str | None = None,
                      from_: str | None = Query(default=None, alias="from"),
                      to: str | None = None, simulated: bool | None = None,
                      db: InventoryDB = Depends(get_db),
                      settings: dict = Depends(get_runtime_settings),
                      principal: Principal = Depends(require_role("viewer"))):
    limit = min(max(limit, 1), 200)
    before = decode_int(cursor, "event")
    rows = db.list_events(type_=type, severity=severity, slot_id=slot_id,
                          before_id=before, limit=500)
    ser = Serializer(db, settings)
    items = _filter(rows, ser, zone_id=zone_id, sku=sku, from_=from_, to=to, simulated=simulated)
    page = items[:limit]
    nxt = None
    if len(items) > limit and page:
        nxt = encode_cursor("event", page[-1]["event_id"])
    return {"items": page, "next_cursor": nxt}


@router.get("/events/export")
async def export_events(request: Request,
                        type: str | None = None, severity: str | None = None,
                        zone_id: str | None = None,
                        from_: str | None = Query(default=None, alias="from"),
                        to: str | None = None,
                        db: InventoryDB = Depends(get_db),
                        settings: dict = Depends(get_runtime_settings),
                        principal: Principal = Depends(require_role("viewer"))):
    rows = db.list_events(type_=type, severity=severity, limit=500)
    ser = Serializer(db, settings)
    items = _filter(rows, ser, zone_id=zone_id, from_=from_, to=to)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["event_id", "ts", "slot_id", "zone_id", "type", "severity", "obs_id", "detail"])
    for e in items:
        writer.writerow([e["event_id"], e["ts"], e["slot_id"], e["zone_id"], e["type"],
                         e["severity"], e["obs_id"], e["detail"]])
    return Response(content=buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=events.csv"})


@router.get("/events/{event_id}")
async def get_event(event_id: str, db: InventoryDB = Depends(get_db),
                    settings: dict = Depends(get_runtime_settings),
                    principal: Principal = Depends(require_role("viewer"))):
    try:
        eid = int(event_id)
    except ValueError:
        raise Problem(404, f"No event {event_id}.", code="event_not_found")
    row = db.get_event(eid)
    if not row:
        raise Problem(404, f"No event {event_id}.", code="event_not_found")
    return Serializer(db, settings).event(row)
