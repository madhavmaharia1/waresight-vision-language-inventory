"""Perception loop. Deterministic orchestration, NOT LLM-controlled.

A fixed camera sees several rack slots. Slot identity comes from the database (each slot has a
normalised ROI), not from the model. We crop each ROI, ask the VLM to read only that crop, and let
the tracker decide what changes. This is how the system "keeps track" of many pallets: identity and
state live in SQL, and the model is a stateless reader called once per slot per frame.
"""
from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image

from .db import InventoryDB
from .pallet_reader import PalletReader
from .tracker import IngestResult, SlotTracker


@dataclass
class SlotOutcome:
    slot_id: str
    read_ok: bool
    latency_s: float
    result: IngestResult | None
    error: str | None = None


def crop_roi(frame: bytes, roi: tuple[float, float, float, float]) -> bytes:
    img = Image.open(io.BytesIO(frame)).convert("RGB")
    w, h = img.size
    x0, y0, x1, y1 = roi
    box = (round(x0 * w), round(y0 * h), max(round(x1 * w), round(x0 * w) + 1), max(round(y1 * h), round(y0 * h) + 1))
    buf = io.BytesIO()
    img.crop(box).save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _save_crop(media_dir: str | Path, obs_id: int, data: bytes) -> str:
    folder = Path(media_dir) / "crops"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"obs_{obs_id}.jpg"
    (folder / name).write_bytes(data)
    return f"crops/{name}"


def process_frame(db: InventoryDB, reader: PalletReader, tracker: SlotTracker,
                  camera_id: str, frame: bytes, image_ref: str | None = None,
                  max_workers: int = 1,
                  on_outcome: Callable[[SlotOutcome], None] | None = None,
                  media_dir: str | Path | None = None,
                  frame_id: int | None = None, job_id: str | None = None,
                  model: str | None = None, simulated: bool = False) -> list[SlotOutcome]:
    """Reads run concurrently (HTTP-bound, so threads are fine) but state updates stay sequential,
    because one SQLite connection is not shared across threads."""
    slots = db.slots_for_camera(camera_id)
    crops = [crop_roi(frame, (s["roi_x0"], s["roi_y0"], s["roi_x1"], s["roi_y1"])) for s in slots]
    if max_workers > 1 and len(crops) > 1:
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            results = list(ex.map(reader.read, crops))
    else:
        results = [reader.read(c) for c in crops]
    outcomes = []
    for slot, crop, res in zip(slots, crops, results):
        if not res.ok:
            db.add_event(slot["slot_id"], "READ_FAILED", "warn", {"error": res.error})
            db.commit()
            outcome = SlotOutcome(slot["slot_id"], False, res.latency_s, None, res.error)
            outcomes.append(outcome)
            if on_outcome:
                on_outcome(outcome)
            continue
        result = tracker.ingest(slot["slot_id"], res.reading, image_ref)
        if result is not None and result.obs_id is not None:
            crop_path = _save_crop(media_dir, result.obs_id, crop) if media_dir else None
            db.update_observation_meta(
                result.obs_id, frame_id=frame_id, crop_path=crop_path, latency_s=res.latency_s,
                attempts=res.attempts, model=model, simulated=simulated, job_id=job_id)
        outcome = SlotOutcome(slot["slot_id"], True, res.latency_s, result)
        outcomes.append(outcome)
        if on_outcome:
            on_outcome(outcome)
    return outcomes
