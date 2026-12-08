from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import StreamingResponse

from ..auth import Principal, require_role
from ..problems import Problem

router = APIRouter(tags=["stream"])

TOPICS = {"slots", "events", "review", "jobs", "health", "notifications", "config"}


@router.get("/stream")
async def stream_events(request: Request,
                        topics: str | None = Query(default=None),
                        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
                        principal: Principal = Depends(require_role("viewer"))):
    selected: set[str] | None = None
    if topics:
        selected = {t.strip() for t in topics.split(",") if t.strip()}
        unknown = selected - TOPICS
        if unknown:
            raise Problem(422, f"Unknown stream topic(s): {', '.join(sorted(unknown))}.",
                          code="validation_error")
        if not selected:
            selected = None
    last_id: int | None = None
    if last_event_id:
        try:
            last_id = int(last_event_id)
        except ValueError:
            raise Problem(422, "Last-Event-ID must be an integer.", code="validation_error")

    hub = request.app.state.hub
    return StreamingResponse(
        hub.stream(topics=selected, last_id=last_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                 "X-Accel-Buffering": "no"},
    )
