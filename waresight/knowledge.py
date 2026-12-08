"""The warehouse knowledge base: documents, embeddings, and a small cosine index.

The assistant's six SQL tools can only answer questions whose shape the schema already supports. Anything
a warehouse operator keeps outside the database — a damage procedure, a put-away rule, a label standard —
is invisible to it. This module turns the warehouse's own text into an index the agent can search.

Documents are built from four sources:

* **events** — every typed event, formatted so the text reads like a sentence
* **skus** — one document per SKU in the master
* **review items** — why a reading was held
* **documents** — free text the client uploads (SOPs, handbooks)

The index is a list of (doc_id, vector) persisted as JSON, with brute-force cosine search. At a few
thousand short documents this is a few milliseconds and needs no vector database.
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .db import InventoryDB

INDEX_VERSION = 1
DEFAULT_INDEX = Path("knowledge/index.json")


@dataclass
class Document:
    doc_id: str
    kind: str
    title: str
    text: str
    source: str = ""
    meta: dict = field(default_factory=dict)

    def embedding_input(self) -> str:
        """EmbeddingGemma expects `title: … | text: …` for documents."""
        return f"title: {self.title} | text: {self.text}"

    def as_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------------------------- sources
def documents_from_db(db: InventoryDB, *, event_limit: int = 2000) -> list[Document]:
    """Build the searchable corpus from the live warehouse database."""
    docs: list[Document] = []

    for row in db.conn.execute(
        "SELECT event_id, ts, slot_id, type, severity, detail_json FROM events "
        "ORDER BY event_id DESC LIMIT ?", (event_limit,)
    ):
        detail = json.loads(row["detail_json"] or "{}")
        bits = ", ".join(f"{k}={v}" for k, v in detail.items() if v not in (None, [], {}))
        docs.append(Document(
            doc_id=f"event:{row['event_id']}",
            kind="event",
            title=f"{row['type']} on {row['slot_id']}",
            text=(f"{row['type']} event on slot {row['slot_id']} at {row['ts']} "
                  f"with severity {row['severity']}" + (f"; {bits}" if bits else "")),
            source="events",
            meta={"slot_id": row["slot_id"], "ts": row["ts"], "severity": row["severity"]},
        ))

    for row in db.conn.execute("SELECT sku, name FROM skus ORDER BY sku"):
        slots = [r[0] for r in db.conn.execute(
            "SELECT slot_id FROM slot_state WHERE sku=? AND occupied=1 ORDER BY slot_id", (row["sku"],))]
        docs.append(Document(
            doc_id=f"sku:{row['sku']}",
            kind="sku",
            title=row["sku"],
            text=(f"{row['sku']} is {row['name']}. "
                  + (f"Held in slots {', '.join(slots)}." if slots else "Not currently in any slot.")),
            source="skus",
            meta={"sku": row["sku"], "slots": slots},
        ))

    for row in db.conn.execute(
        """SELECT o.obs_id, o.slot_id, o.review_reason, o.ts FROM observations o
           LEFT JOIN review_resolutions r USING(obs_id)
           WHERE o.status='review' AND r.obs_id IS NULL ORDER BY o.obs_id DESC LIMIT 500"""
    ):
        docs.append(Document(
            doc_id=f"review:{row['obs_id']}",
            kind="review",
            title=f"Review item {row['obs_id']}",
            text=(f"Observation {row['obs_id']} on slot {row['slot_id']} was held for review: "
                  f"{row['review_reason']}."),
            source="review",
            meta={"slot_id": row["slot_id"], "obs_id": row["obs_id"]},
        ))
    return docs


def documents_from_files(folder: Path) -> list[Document]:
    """One document per uploaded text/markdown file (the client's SOPs and handbooks)."""
    docs = []
    if not folder.is_dir():
        return docs
    for path in sorted(folder.glob("*")):
        if path.suffix.lower() not in {".md", ".txt"}:
            continue
        body = path.read_text(errors="replace").strip()
        if not body:
            continue
        # A markdown heading becomes the title when there is one.
        title = path.stem.replace("-", " ").replace("_", " ")
        first = body.splitlines()[0].lstrip("#").strip()
        if first and len(first) < 80:
            title = first
        # Chunk on markdown headings. A whole handbook as ONE document is unretrievable: it competes with
        # hundreds of short records and its mean embedding matches everything weakly. One section per
        # document, titled with its heading, retrieves sharply.
        for index, (section_title, section_text) in enumerate(_split_sections(body, title)):
            docs.append(Document(
                doc_id=f"doc:{path.stem}#{index}",
                kind="document",
                title=section_title,
                text=section_text,
                source=str(path),
                meta={"path": str(path), "section": section_title},
            ))
    return docs


def _split_sections(body: str, fallback_title: str) -> list[tuple[str, str]]:
    """Split markdown into (heading, body) sections; text before the first heading becomes one section."""
    sections, current_title, buffer = [], None, []
    for line in body.splitlines():
        if line.startswith("#"):
            if buffer and "".join(buffer).strip():
                sections.append((current_title or fallback_title, "\n".join(buffer).strip()))
            current_title, buffer = line.lstrip("#").strip() or fallback_title, []
        else:
            buffer.append(line)
    if buffer and "".join(buffer).strip():
        sections.append((current_title or fallback_title, "\n".join(buffer).strip()))
    return sections or [(fallback_title, body)]


# ----------------------------------------------------------------------------------------------- index
class KnowledgeIndex:
    """A flat cosine index over `Document`s. Persisted as one JSON file."""

    def __init__(self, embedder, path: Path | None = None):
        self.embedder = embedder
        self.path = Path(path) if path else DEFAULT_INDEX
        self.documents: list[Document] = []
        self.vectors: list[list[float]] = []
        self.built_at: str | None = None

    # -- build / persist ---------------------------------------------------------------
    def build(self, documents: list[Document]) -> None:
        seen, unique = set(), []
        for doc in documents:
            if doc.doc_id in seen:
                continue
            seen.add(doc.doc_id)
            unique.append(doc)
        self.documents = unique
        self.vectors = self.embedder.encode([d.embedding_input() for d in unique], query=False)
        self.built_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({
            "version": INDEX_VERSION,
            "embedder": getattr(self.embedder, "name", "unknown"),
            "semantic": bool(getattr(self.embedder, "semantic", False)),
            "dim": len(self.vectors[0]) if self.vectors else 0,
            "built_at": self.built_at,
            "documents": [d.as_dict() for d in self.documents],
            "vectors": self.vectors,
        }))

    def load(self) -> bool:
        if not self.path.is_file():
            return False
        data = json.loads(self.path.read_text())
        if data.get("version") != INDEX_VERSION:
            return False
        self.documents = [Document(**d) for d in data["documents"]]
        self.vectors = data["vectors"]
        self.built_at = data.get("built_at")
        return True

    # -- query -------------------------------------------------------------------------
    def search(self, query: str, k: int = 5, min_score: float = 0.55) -> list[tuple[Document, float]]:
        if not self.documents:
            return []
        [q] = self.embedder.encode([query], query=True)
        scored = [(doc, _cosine(q, vec)) for doc, vec in zip(self.documents, self.vectors)]
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return [(doc, round(score, 4)) for doc, score in scored[:k] if score >= min_score]

    def stats(self) -> dict:
        kinds: dict[str, int] = {}
        for doc in self.documents:
            kinds[doc.kind] = kinds.get(doc.kind, 0) + 1
        return {"documents": len(self.documents), "kinds": kinds,
                "built_at": self.built_at, "path": str(self.path),
                "semantic": bool(getattr(self.embedder, "semantic", False))}


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def build_index(db: InventoryDB, embedder, *, docs_dir: Path = Path("knowledge/documents"),
                path: Path | None = None) -> KnowledgeIndex:
    """Rebuild from the database plus any uploaded documents."""
    index = KnowledgeIndex(embedder, path)
    index.build(documents_from_db(db) + documents_from_files(docs_dir))
    index.save()
    return index
