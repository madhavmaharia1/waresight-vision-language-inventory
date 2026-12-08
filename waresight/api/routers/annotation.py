"""Ground-truth annotation sets used to score label reading."""
from __future__ import annotations

import io
import json
import uuid
from typing import Any

from fastapi import APIRouter, Body, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from PIL import Image, UnidentifiedImageError

from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db, get_media
from ..media import MediaStore
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import iso

router = APIRouter(tags=["annotation"])

MAX_BYTES = 20 * 1024 * 1024
_INSTRUCTION = "Count the pallets visible in this image and list the readable labels."


def _item(row: dict) -> dict:
    return {
        "item_id": row["item_id"], "set_id": row["set_id"],
        "image_url": f"/api/v1/annotation/items/{row['item_id']}/image",
        "pallet_count": row["pallet_count"],
        "pallets": json.loads(row["pallets_json"] or "[]"),
        "notes": row["notes"], "annotator": row["annotator"],
        "updated_at": iso(row["updated_at"]),
    }


def _set(row: dict, items: int, annotated: int) -> dict:
    return {"set_id": row["set_id"], "name": row["name"],
            "created_at": iso(row["created_at"]), "items": items, "annotated": annotated}


def _set_stats(db: InventoryDB, set_id: str) -> tuple[int, int]:
    total = db.conn.execute(
        "SELECT COUNT(*) FROM annotation_items WHERE set_id=?", (set_id,)).fetchone()[0]
    annotated = db.conn.execute(
        "SELECT COUNT(*) FROM annotation_items WHERE set_id=? AND pallet_count IS NOT NULL",
        (set_id,)).fetchone()[0]
    return total, annotated


def _annotation_dir(media: MediaStore):
    folder = media.root / "annotation"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _write_image(media: MediaStore, data: bytes, item_id: str) -> str:
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGB")
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=88)
            data = buf.getvalue()
    except (UnidentifiedImageError, OSError):
        raise Problem(422, "The uploaded file is not a valid image.", code="invalid_image")
    target = _annotation_dir(media) / f"{item_id}.jpg"
    target.write_bytes(data)
    return f"annotation/{item_id}.jpg"


@router.get("/annotation/sets")
async def list_annotation_sets(db: InventoryDB = Depends(get_db),
                               principal: Principal = Depends(require_role("viewer"))):
    out = []
    for row in db.conn.execute("SELECT * FROM annotation_sets ORDER BY created_at DESC"):
        total, annotated = _set_stats(db, row["set_id"])
        out.append(_set(dict(row), total, annotated))
    return out


@router.post("/annotation/sets", status_code=201)
async def create_annotation_set(body: dict = Body(...), db: InventoryDB = Depends(get_db),
                                principal: Principal = Depends(require_role("operator"))):
    name = str(body.get("name") or "").strip()
    if not name:
        raise Problem(422, "Name the annotation set.", code="validation_error")
    set_id = f"set-{uuid.uuid4().hex[:8]}"
    db.conn.execute(
        "INSERT INTO annotation_sets(set_id,name,created_at) VALUES (?,?,?)",
        (set_id, name, db.clock()))
    db.commit()
    row = db.conn.execute("SELECT * FROM annotation_sets WHERE set_id=?", (set_id,)).fetchone()
    return _set(dict(row), 0, 0)


@router.get("/annotation/sets/{set_id}/items")
async def list_annotation_items(set_id: str, limit: int = 50, cursor: str | None = None,
                                annotated: bool | None = None,
                                db: InventoryDB = Depends(get_db),
                                principal: Principal = Depends(require_role("viewer"))):
    if not db.conn.execute("SELECT 1 FROM annotation_sets WHERE set_id=?", (set_id,)).fetchone():
        raise Problem(404, f"No annotation set {set_id}.", code="annotation_set_not_found")
    limit = min(max(limit, 1), 200)
    offset = decode_int(cursor, "annotation") or 0
    q, args = "SELECT * FROM annotation_items WHERE set_id=?", [set_id]
    if annotated is True:
        q += " AND pallet_count IS NOT NULL"
    elif annotated is False:
        q += " AND pallet_count IS NULL"
    q += " ORDER BY updated_at DESC, item_id LIMIT ? OFFSET ?"
    args.extend([limit + 1, offset])
    rows = [dict(r) for r in db.conn.execute(q, args)]
    page = rows[:limit]
    nxt = encode_cursor("annotation", offset + limit) if len(rows) > limit else None
    return {"items": [_item(r) for r in page], "next_cursor": nxt}


@router.post("/annotation/sets/{set_id}/items", status_code=201)
async def add_annotation_item(set_id: str, file: UploadFile | None = File(default=None),
                              obs_id: int | None = Form(default=None),
                              db: InventoryDB = Depends(get_db),
                              media: MediaStore = Depends(get_media),
                              principal: Principal = Depends(require_role("operator"))):
    if not db.conn.execute("SELECT 1 FROM annotation_sets WHERE set_id=?", (set_id,)).fetchone():
        raise Problem(404, f"No annotation set {set_id}.", code="annotation_set_not_found")
    data = None
    if file is not None:
        data = await file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise Problem(413, "The image is larger than 20 MB.", code="image_too_large")
    elif obs_id is not None:
        obs = db.get_observation(int(obs_id))
        if not obs:
            raise Problem(404, f"No observation {obs_id}.", code="observation_not_found")
        if not obs.get("crop_path"):
            raise Problem(409, "That observation has no stored crop.", code="no_crop")
        try:
            data = media.resolve(obs["crop_path"]).read_bytes()
        except Problem:
            raise Problem(404, "The observation crop is missing.", code="no_crop")
    else:
        raise Problem(422, "Provide a file or an obs_id.", code="validation_error")

    item_id = f"it-{uuid.uuid4().hex[:10]}"
    rel = _write_image(media, data, item_id)
    db.conn.execute(
        """INSERT INTO annotation_items(item_id,set_id,image_path,pallet_count,pallets_json,
             notes,annotator,updated_at) VALUES (?,?,?,?,?,?,?,?)""",
        (item_id, set_id, rel, None, "[]", None, None, db.clock()))
    db.commit()
    row = db.conn.execute("SELECT * FROM annotation_items WHERE item_id=?", (item_id,)).fetchone()
    return _item(dict(row))


@router.put("/annotation/items/{item_id}")
async def save_annotation_item(item_id: str, body: dict = Body(...),
                               db: InventoryDB = Depends(get_db),
                               principal: Principal = Depends(require_role("operator"))):
    row = db.conn.execute("SELECT * FROM annotation_items WHERE item_id=?", (item_id,)).fetchone()
    if not row:
        raise Problem(404, f"No annotation item {item_id}.", code="annotation_item_not_found")
    try:
        count = int(body.get("pallet_count", 0))
    except (TypeError, ValueError):
        raise Problem(422, "pallet_count must be an integer.", code="validation_error")
    if count < 0:
        raise Problem(422, "pallet_count cannot be negative.", code="validation_error")
    pallets = body.get("pallets") or []
    if not isinstance(pallets, list):
        raise Problem(422, "pallets must be an array.", code="validation_error")
    clean = []
    for pallet in pallets:
        if not isinstance(pallet, dict):
            raise Problem(422, "Each pallet must be an object.", code="validation_error")
        clean.append({
            "load_state": str(pallet.get("load_state") or "loaded"),
            "label_text": pallet.get("label_text"),
            "sku": pallet.get("sku"),
            "damage": [str(d) for d in (pallet.get("damage") or [])],
            "legible": bool(pallet.get("legible", True)),
        })
    db.conn.execute(
        """UPDATE annotation_items SET pallet_count=?,pallets_json=?,notes=?,annotator=?,updated_at=?
           WHERE item_id=?""",
        (count, json.dumps(clean), body.get("notes"), principal.username, db.clock(), item_id))
    db.commit()
    updated = db.conn.execute("SELECT * FROM annotation_items WHERE item_id=?", (item_id,)).fetchone()
    return _item(dict(updated))


@router.delete("/annotation/items/{item_id}", status_code=204)
async def delete_annotation_item(item_id: str, db: InventoryDB = Depends(get_db),
                                 principal: Principal = Depends(require_role("operator"))):
    row = db.conn.execute("SELECT * FROM annotation_items WHERE item_id=?", (item_id,)).fetchone()
    if not row:
        raise Problem(404, f"No annotation item {item_id}.", code="annotation_item_not_found")
    db.conn.execute("DELETE FROM annotation_items WHERE item_id=?", (item_id,))
    db.commit()
    return None


@router.get("/annotation/items/{item_id}/image")
async def annotation_item_image(item_id: str, request: Request,
                                db: InventoryDB = Depends(get_db),
                                media: MediaStore = Depends(get_media)):
    row = db.conn.execute(
        "SELECT image_path FROM annotation_items WHERE item_id=?", (item_id,)).fetchone()
    if not row:
        raise Problem(404, f"No annotation item {item_id}.", code="annotation_item_not_found")
    return media.image_response(row["image_path"], request)


@router.get("/annotation/sets/{set_id}/export")
async def export_annotation_set(set_id: str, format: str = Query("counts", pattern="^(counts|full)$"),
                                db: InventoryDB = Depends(get_db),
                                media: MediaStore = Depends(get_media),
                                principal: Principal = Depends(require_role("viewer"))):
    if not db.conn.execute("SELECT 1 FROM annotation_sets WHERE set_id=?", (set_id,)).fetchone():
        raise Problem(404, f"No annotation set {set_id}.", code="annotation_set_not_found")
    rows = [dict(r) for r in db.conn.execute(
        """SELECT * FROM annotation_items WHERE set_id=? AND pallet_count IS NOT NULL
           ORDER BY item_id""", (set_id,))]
    lines = []
    for row in rows:
        base = {"id": row["item_id"], "image": row["image_path"],
                "instruction": _INSTRUCTION}
        if format == "counts":
            base["output"] = {"pallet_count": row["pallet_count"]}
        else:
            base["output"] = {"pallet_count": row["pallet_count"],
                              "pallets": json.loads(row["pallets_json"] or "[]")}
            base["notes"] = row["notes"]
        lines.append(json.dumps(base))
    return Response(content="\n".join(lines) + ("\n" if lines else ""),
                    media_type="application/x-ndjson")
