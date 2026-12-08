"""Knowledge base endpoints: rebuild the index, upload operator documents, search it."""
from __future__ import annotations

import shutil
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, Query, Request, UploadFile

from ...db import InventoryDB
from ...knowledge import KnowledgeIndex, build_index, documents_from_files
from ..auth import Principal, require_role
from ..deps import get_db

router = APIRouter(tags=["knowledge"])

DOCS_DIR = Path("knowledge/documents")
MAX_BYTES = 2 * 1024 * 1024
ALLOWED = {".md", ".txt"}


def get_index(request: Request, db: InventoryDB = Depends(get_db)) -> KnowledgeIndex:
    """The process-wide index, built on first use."""
    return shared_index(request.app.state, db)


def _all_documents(db: InventoryDB):
    from ...knowledge import documents_from_db
    return documents_from_db(db) + documents_from_files(DOCS_DIR)


def shared_index(state, db: InventoryDB) -> KnowledgeIndex:
    """One index per process, shared by the chat agent and the Knowledge page.

    Both entry points must see the same object: the page can rebuild or upload a document, and the
    agent has to answer from that, not from a stale copy loaded at startup.
    """
    if getattr(state, "embedder", None) is None:
        from ...embedder import get_embedder
        state.embedder = get_embedder()
    index = getattr(state, "knowledge", None)
    if index is None:
        index = KnowledgeIndex(state.embedder, Path("knowledge/index.json"))
        if not index.load():
            index.build(_all_documents(db))
            index.save()
        state.knowledge = index
    return index


def rebuild(request: Request, db: InventoryDB) -> KnowledgeIndex:
    path = Path("knowledge/index.json")
    index = build_index(db, request.app.state.embedder, docs_dir=DOCS_DIR, path=path)
    request.app.state.knowledge = index
    return index


@router.get("/knowledge/status")
async def knowledge_status(index: KnowledgeIndex = Depends(get_index),
                           principal: Principal = Depends(require_role("viewer"))):
    return index.stats()


@router.get("/knowledge/search")
async def knowledge_search(q: str = Query(..., min_length=1), k: int = 5,
                           index: KnowledgeIndex = Depends(get_index),
                           principal: Principal = Depends(require_role("viewer"))):
    hits = index.search(q, k=min(max(k, 1), 20))
    return {"query": q, "results": [
        {"id": doc.doc_id, "kind": doc.kind, "title": doc.title, "text": doc.text[:600], "score": score}
        for doc, score in hits]}


@router.post("/knowledge/rebuild")
async def knowledge_rebuild(request: Request, db: InventoryDB = Depends(get_db),
                            principal: Principal = Depends(require_role("admin"))):
    index = rebuild(request, db)
    return index.stats()


@router.get("/knowledge/documents")
async def list_documents(principal: Principal = Depends(require_role("viewer"))):
    out = []
    if DOCS_DIR.is_dir():
        for path in sorted(DOCS_DIR.iterdir()):
            if path.suffix.lower() in ALLOWED:
                out.append({"name": path.name, "bytes": path.stat().st_size,
                            "text": path.read_text(errors="replace")[:2000]})
    return out


@router.post("/knowledge/documents", status_code=201)
async def upload_document(request: Request, file: UploadFile = File(...),
                          db: InventoryDB = Depends(get_db),
                          principal: Principal = Depends(require_role("admin"))):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED:
        from ..problems import Problem
        raise Problem(415, "Only .md and .txt documents are accepted.", code="unsupported_media_type")
    data = await file.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        from ..problems import Problem
        raise Problem(413, "Document is larger than 2 MB.", code="payload_too_large")
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    name = Path(file.filename).name
    (DOCS_DIR / name).write_bytes(data)
    index = rebuild(request, db)
    return {"name": name, "stats": index.stats()}


@router.delete("/knowledge/documents/{name}", status_code=204)
async def delete_document(name: str, request: Request, db: InventoryDB = Depends(get_db),
                          principal: Principal = Depends(require_role("admin"))):
    from ..problems import Problem
    target = DOCS_DIR / Path(name).name
    if not target.is_file():
        raise Problem(404, f"No document {name}.", code="document_not_found")
    target.unlink()
    rebuild(request, db)
    return None
