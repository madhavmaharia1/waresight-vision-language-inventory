from __future__ import annotations

import json
import threading
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ...agent import ChatAgent
from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings
from .knowledge import shared_index
from ..job_service import get_agent_client, start_frame_job
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import Serializer

router = APIRouter(prefix="/chat", tags=["chat"])

SUGGESTIONS = [
    "How many slots are occupied in Aisle A?",
    "Which pallets look damaged?",
    "What is in the review queue?",
    "Show recent wrong-location events",
    "Where is SKU-2002?",
]


class CreateConversation(BaseModel):
    title: str | None = None


class RenameConversation(BaseModel):
    title: str


class ChatContext(BaseModel):
    page: str | None = None
    slot_id: str | None = None
    zone_id: str | None = None
    sku: str | None = None


class ChatRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    context: ChatContext | None = None


class Decision(BaseModel):
    decision: Literal["approve", "deny"]


def _conversation(db: InventoryDB, conv_id: str) -> dict:
    row = db.conn.execute("SELECT * FROM conversations WHERE conv_id=?", (conv_id,)).fetchone()
    if not row:
        raise Problem(404, f"No conversation {conv_id}.", code="conversation_not_found")
    return dict(row)


@router.get("/conversations")
async def list_conversations(request: Request, limit: int = 50, cursor: str | None = None,
                             db: InventoryDB = Depends(get_db),
                             settings: dict = Depends(get_runtime_settings),
                             principal: Principal = Depends(require_role("viewer"))):
    limit = min(max(limit, 1), 200)
    ser = Serializer(db, settings)
    rows = [dict(r) for r in db.conn.execute(
        "SELECT * FROM conversations ORDER BY updated_at DESC, conv_id DESC")]
    offset = decode_int(cursor, "conv") or 0
    page = rows[offset:offset + limit]
    nxt = encode_cursor("conv", offset + limit) if offset + limit < len(rows) else None
    return {"items": [ser.conversation(r) for r in page], "next_cursor": nxt}


@router.post("/conversations", status_code=201)
async def create_conversation(body: CreateConversation, request: Request,
                              db: InventoryDB = Depends(get_db),
                              settings: dict = Depends(get_runtime_settings),
                              principal: Principal = Depends(require_role("viewer"))):
    conv_id = f"conv-{uuid.uuid4().hex[:12]}"
    title = (body.title or "New chat").strip() or "New chat"
    ts = db.clock()
    db.conn.execute(
        "INSERT INTO conversations(conv_id,title,created_by,created_at,updated_at) VALUES (?,?,?,?,?)",
        (conv_id, title, principal.username, ts, ts))
    db.commit()
    row = _conversation(db, conv_id)
    return Serializer(db, settings).conversation(row, 0)


@router.get("/conversations/{conv_id}")
async def get_conversation(conv_id: str, db: InventoryDB = Depends(get_db),
                           settings: dict = Depends(get_runtime_settings),
                           principal: Principal = Depends(require_role("viewer"))):
    row = _conversation(db, conv_id)
    ser = Serializer(db, settings)
    messages = [ser.message(dict(r)) for r in db.conn.execute(
        "SELECT * FROM messages WHERE conv_id=? ORDER BY msg_id", (conv_id,))]
    return {"conversation": ser.conversation(row), "messages": messages}


@router.patch("/conversations/{conv_id}")
async def rename_conversation(conv_id: str, body: RenameConversation,
                              db: InventoryDB = Depends(get_db),
                              settings: dict = Depends(get_runtime_settings),
                              principal: Principal = Depends(require_role("viewer"))):
    _conversation(db, conv_id)
    title = body.title.strip()
    if not title:
        raise Problem(422, "title cannot be empty.", code="validation_error")
    db.conn.execute("UPDATE conversations SET title=?, updated_at=? WHERE conv_id=?",
                    (title, db.clock(), conv_id))
    db.commit()
    return Serializer(db, settings).conversation(_conversation(db, conv_id))


@router.delete("/conversations/{conv_id}", status_code=204)
async def delete_conversation(conv_id: str, db: InventoryDB = Depends(get_db),
                              principal: Principal = Depends(require_role("viewer"))):
    _conversation(db, conv_id)
    db.conn.execute("DELETE FROM conversations WHERE conv_id=?", (conv_id,))
    db.commit()


@router.get("/suggestions")
async def get_chat_suggestions(page: str | None = None, slot_id: str | None = None,
                               zone_id: str | None = None,
                               principal: Principal = Depends(require_role("viewer"))):
    if slot_id:
        return [f"What is in slot {slot_id}?", f"When was {slot_id} last read?",
                f"Show the event history of {slot_id}", "Is the reading stale?"]
    if zone_id:
        return [f"How many slots are occupied in {zone_id}?",
                f"Show damaged pallets in {zone_id}", "What changed recently?"]
    return SUGGESTIONS


@router.post("/conversations/{conv_id}/messages")
async def send_message(conv_id: str, body: ChatRequest, request: Request,
                       db: InventoryDB = Depends(get_db),
                       settings: dict = Depends(get_runtime_settings),
                       principal: Principal = Depends(require_role("viewer"))):
    _conversation(db, conv_id)
    allowed, retry = request.app.state.rate.allow(principal.user_id)
    if not allowed:
        raise Problem(429, "Too many chat requests.", code="rate_limited")
    state = request.app.state
    stop_event = threading.Event()
    state.chat_stops[conv_id] = stop_event
    client = get_agent_client(state)
    ep = state.settings.agent
    context = body.context.model_dump(exclude_none=True) if body.context else None

    def gen():
        try:
            knowledge = shared_index(state, db)
        except Exception:  # an embedding failure must not take chat down; tools still work
            knowledge = None
        agent = ChatAgent(client, ep.model, db, temperature=ep.temperature,
                          extra_body=ep.extra_body, max_tokens=ep.max_tokens,
                          stop_event=stop_event, knowledge=knowledge)
        agent.load_conversation(conv_id)
        event_id = 0
        try:
            for event, data in agent.ask_stream(body.content, conv_id=conv_id,
                                                actor=principal.username, context=context):
                event_id += 1
                yield f"id: {event_id}\nevent: {event}\ndata: {json.dumps(data, default=str)}\n\n"
        finally:
            state.chat_stops.pop(conv_id, None)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.post("/conversations/{conv_id}/stop", status_code=204)
async def stop_generation(conv_id: str, request: Request, db: InventoryDB = Depends(get_db),
                          principal: Principal = Depends(require_role("viewer"))):
    _conversation(db, conv_id)
    event = request.app.state.chat_stops.get(conv_id)
    if event:
        event.set()
    return StreamingResponse(iter(()), media_type="text/plain", status_code=204)


@router.post("/approvals/{approval_id}/decision")
async def decide_approval(approval_id: str, body: Decision, request: Request,
                          db: InventoryDB = Depends(get_db),
                          settings: dict = Depends(get_runtime_settings),
                          principal: Principal = Depends(require_role("operator"))):
    row = db.conn.execute("SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone()
    if not row:
        raise Problem(404, f"No approval {approval_id}.", code="approval_not_found")
    row = dict(row)
    if row["status"] != "pending":
        raise Problem(409, f"Approval is already {row['status']}.", code="approval_resolved")
    status = "approved" if body.decision == "approve" else "denied"
    db.conn.execute("UPDATE approvals SET status=?, decided_by=?, decided_at=? WHERE approval_id=?",
                    (status, principal.username, db.clock(), approval_id))
    if row["call_id"]:
        db.conn.execute("UPDATE tool_calls SET status=? WHERE call_id=?",
                        ("ok" if status == "approved" else "denied", row["call_id"]))
    db.add_audit_log(principal.username, "approval.decide", approval_id,
                     {"decision": body.decision, "action": row["action"]})
    db.commit()
    args = json.loads(row["args_json"] or "{}")
    if status == "approved":
        _execute_approved(request, db, row["action"], args, principal.username, settings)
    row = dict(db.conn.execute("SELECT * FROM approvals WHERE approval_id=?", (approval_id,)).fetchone())
    return Serializer(db, settings).approval(row)


def _execute_approved(request: Request, db: InventoryDB, action: str, args: dict,
                      actor: str, settings: dict) -> None:
    if action == "change_expected_sku" and args.get("slot_id"):
        db.conn.execute("UPDATE slots SET expected_sku=? WHERE slot_id=?",
                        (str(args.get("sku", "")).upper(), args["slot_id"]))
        db.add_event(args["slot_id"], "MANUAL_OVERRIDE", "warn",
                     {"reason": "agent-approved expected SKU change", "by": actor})
        db.commit()
    elif action == "request_fresh_reading" and args.get("slot_id"):
        row = db.conn.execute("SELECT camera_id FROM slots WHERE slot_id=?",
                              (args["slot_id"],)).fetchone()
        if row:
            frame = db.latest_frame(row[0])
            if frame:
                job_id = f"job-{uuid.uuid4().hex[:8]}"
                total = len(db.slots_for_camera(row[0]))
                db.add_job(job_id, "reread_slot", row[0], "queued", actor,
                           {"progress": {"done": 0, "total": total}, "outcomes": [],
                            "frame_id": frame["frame_id"]})
                path = request.app.state.media.resolve(frame["path"])
                start_frame_job(request.app, job_id, row[0], path.read_bytes(), frame["path"],
                                frame["frame_id"], bool(frame["simulated"]))
