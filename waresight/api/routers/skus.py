from __future__ import annotations

import csv
import io

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from pydantic import BaseModel

from ...db import InventoryDB
from ..auth import Principal, require_role
from ..deps import get_db, get_runtime_settings
from ..pagination import decode_int, encode_cursor
from ..problems import Problem
from ..serializers import Serializer

router = APIRouter(prefix="/skus", tags=["skus"])


class SkuCreate(BaseModel):
    sku: str
    name: str


class SkuUpdate(BaseModel):
    name: str


@router.get("")
async def list_skus(request: Request, limit: int = 50, cursor: str | None = None,
                    q: str | None = None, db: InventoryDB = Depends(get_db),
                    settings: dict = Depends(get_runtime_settings),
                    principal: Principal = Depends(require_role("viewer"))):
    limit = min(max(limit, 1), 200)
    ser = Serializer(db, settings)
    rows = [ser.sku(r) for r in db.list_skus(q)]
    offset = decode_int(cursor, "sku") or 0
    page = rows[offset:offset + limit]
    nxt = encode_cursor("sku", offset + limit) if offset + limit < len(rows) else None
    return {"items": page, "next_cursor": nxt}


@router.get("/{sku}/locations")
async def get_sku_locations(sku: str, db: InventoryDB = Depends(get_db),
                            settings: dict = Depends(get_runtime_settings),
                            principal: Principal = Depends(require_role("viewer"))):
    data = Serializer(db, settings).sku_locations(sku)
    if not data:
        raise Problem(404, f"No SKU {sku}.", code="sku_not_found")
    return data


@router.post("", status_code=201)
async def create_sku(body: SkuCreate, request: Request, db: InventoryDB = Depends(get_db),
                     settings: dict = Depends(get_runtime_settings),
                     principal: Principal = Depends(require_role("reviewer"))):
    sku = body.sku.strip().upper()
    if not sku or not body.name.strip():
        raise Problem(422, "sku and name are required.", code="validation_error")
    if db.sku_exists(sku):
        raise Problem(409, f"SKU {sku} already exists.", code="sku_exists")
    db.upsert_sku(sku, body.name.strip())
    db.add_audit_log(principal.username, "sku.create", sku, body.model_dump())
    return Serializer(db, settings).sku(db.get_sku(sku))


@router.put("/{sku}")
async def update_sku(sku: str, body: SkuUpdate, db: InventoryDB = Depends(get_db),
                     settings: dict = Depends(get_runtime_settings),
                     principal: Principal = Depends(require_role("reviewer"))):
    row = db.get_sku(sku)
    if not row:
        raise Problem(404, f"No SKU {sku}.", code="sku_not_found")
    db.upsert_sku(row["sku"], body.name.strip())
    db.add_audit_log(principal.username, "sku.update", row["sku"], {"name": body.name})
    return Serializer(db, settings).sku(db.get_sku(row["sku"]))


@router.delete("/{sku}", status_code=204)
async def delete_sku(sku: str, db: InventoryDB = Depends(get_db),
                     principal: Principal = Depends(require_role("admin"))):
    row = db.get_sku(sku)
    if not row:
        raise Problem(404, f"No SKU {sku}.", code="sku_not_found")
    if not db.delete_sku(row["sku"]):
        raise Problem(409, "SKU is still referenced by slots or pallets.", code="sku_in_use")
    db.add_audit_log(principal.username, "sku.delete", row["sku"], {})


@router.post("/import")
async def import_skus(request: Request, file: UploadFile = File(...),
                      dry_run: bool = Form(False),
                      db: InventoryDB = Depends(get_db),
                      settings: dict = Depends(get_runtime_settings),
                      principal: Principal = Depends(require_role("reviewer"))):
    raw = await file.read()
    if len(raw) > 5 * 1024 * 1024:
        raise Problem(413, "CSV is too large.", code="upload_too_large")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Problem(415, "CSV must be UTF-8.", code="unsupported_media_type")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "sku" not in {f.lower() for f in reader.fieldnames}:
        raise Problem(422, "CSV needs columns: sku,name", code="validation_error")
    created = updated = 0
    errors = []
    for i, row in enumerate(reader, start=2):
        sku = (row.get("sku") or "").strip().upper()
        name = (row.get("name") or "").strip()
        if not sku or not name:
            errors.append({"row": i, "message": "sku and name are required"})
            continue
        exists = db.sku_exists(sku)
        if exists:
            updated += 1
        else:
            created += 1
        if not dry_run:
            db.upsert_sku(sku, name)
    if not dry_run:
        db.add_audit_log(principal.username, "sku.import", None,
                         {"created": created, "updated": updated, "errors": len(errors)})
    return {"created": created, "updated": updated, "errors": errors}
