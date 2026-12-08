"""Reconciliation: turns noisy per-frame readings into stable slot state and events.

Why this exists: a VLM is non-deterministic and sometimes wrong. One bad frame must not
create a PALLET_REMOVED event. So the model proposes, this module disposes:
  1. Gate     - low confidence, inconsistent counts, over-capacity or unknown SKUs go to review.
  2. Compare  - normalise the reading to a small signature and compare with committed state.
  3. Debounce - a changed signature must repeat `commit_streak` times in a row to be committed.
  4. Diff     - only on commit, emit typed events from the (old state -> new state) difference.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .db import InventoryDB
from .schemas import SceneReading


@dataclass
class IngestResult:
    status: str                       # unchanged | pending | committed | review
    obs_id: int
    events: list[str] = field(default_factory=list)
    reason: str | None = None


def signature(reading: SceneReading) -> dict:
    if not reading.pallets:
        return {"occupied": False, "load_state": None, "sku": None, "label_text": None, "damage": []}
    p = reading.pallets[0]
    return {"occupied": True, "load_state": p.load_state, "sku": p.sku, "label_text": p.label_text,
            "damage": sorted(set(p.damage))}


def _comparable(sig: dict) -> dict:
    """Fields that decide whether two signatures are 'the same'. label_text is excluded on purpose:
    OCR jitter between frames would otherwise cause endless pending states."""
    return {k: sig[k] for k in ("occupied", "load_state", "sku", "damage")}


class SlotTracker:
    def __init__(self, db: InventoryDB, commit_streak: int = 2, min_confidence: float = 0.5):
        self.db, self.k, self.min_conf = db, commit_streak, min_confidence

    # ---- gate ---------------------------------------------------------------------------
    def _review_reason(self, slot: dict, reading: SceneReading) -> str | None:
        confs = [p.confidence for p in reading.pallets] or [reading.scene_confidence]
        if min(confs) < self.min_conf or reading.scene_confidence < self.min_conf:
            return f"low confidence ({min(confs + [reading.scene_confidence]):.2f} < {self.min_conf})"
        if reading.pallet_count != len(reading.pallets):
            return "pallet_count does not match pallet list"
        if len(reading.pallets) > slot["capacity"]:
            return f"{len(reading.pallets)} pallets seen in a slot of capacity {slot['capacity']}"
        if reading.pallets and reading.pallets[0].sku and self.db.sku_count() > 0 \
                and not self.db.sku_exists(reading.pallets[0].sku):
            return f"SKU {reading.pallets[0].sku} not in SKU master"
        return None

    # ---- review gate --------------------------------------------------------------------
    def _raise_review(self, slot_id: str, rjson: str, conf: float, reason: str,
                      image_ref: str | None) -> IngestResult:
        """Open a review item, or fold this sighting into the one already open.

        A camera re-reads the same slot every cycle, so a problem that persists (an unknown SKU, a
        low-confidence frame) would otherwise open a new review item every few minutes. An operator
        sees five identical rows and has to resolve the same thing five times. One open item per
        (slot, reason) is the unit of work; later sightings only bump its count and time.
        """
        db = self.db
        # The review_resolutions table arrives with the frontend migration; on a bare schema nothing can
        # be resolved yet, so the join is simply omitted rather than failing.
        has_resolutions = bool(db.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_resolutions'").fetchone())
        join = "LEFT JOIN review_resolutions r USING(obs_id)" if has_resolutions else ""
        open_clause = "AND r.obs_id IS NULL" if has_resolutions else ""
        existing = db.conn.execute(
            f"""SELECT o.obs_id FROM observations o {join}
               WHERE o.slot_id=? AND o.status='review' AND o.review_reason=? {open_clause}
               ORDER BY o.obs_id LIMIT 1""",
            (slot_id, reason)).fetchone()
        if existing is not None:
            db.bump_review_sighting(existing["obs_id"], rjson, conf)
            db.add_event(slot_id, "NEEDS_REVIEW", "warn",
                         {"reason": reason, "recurrence": True}, existing["obs_id"])
            db.commit()
            return IngestResult("review", existing["obs_id"], ["NEEDS_REVIEW"], reason)

        obs = db.add_observation(slot_id, rjson, conf, "review", reason, image_ref)
        db.add_event(slot_id, "NEEDS_REVIEW", "warn", {"reason": reason, "recurrence": False}, obs)
        db.commit()
        return IngestResult("review", obs, ["NEEDS_REVIEW"], reason)

    # ---- main entry ---------------------------------------------------------------------
    def ingest(self, slot_id: str, reading: SceneReading, image_ref: str | None = None) -> IngestResult:
        db = self.db
        slot = db.conn.execute("SELECT * FROM slots WHERE slot_id=?", (slot_id,)).fetchone()
        if slot is None:
            raise KeyError(f"unknown slot {slot_id}")
        slot = dict(slot)
        rjson = reading.model_dump_json()
        conf = min([p.confidence for p in reading.pallets] + [reading.scene_confidence])

        reason = self._review_reason(slot, reading)
        if reason:
            return self._raise_review(slot_id, rjson, conf, reason, image_ref)

        new = signature(reading)
        state = db.get_state(slot_id)

        if state is None:  # first sighting becomes the baseline, no change events
            obs = db.add_observation(slot_id, rjson, conf, "committed", None, image_ref)
            db.write_state(slot_id, occupied=new["occupied"], load_state=new["load_state"], sku=new["sku"],
                           label_text=new["label_text"], damage=new["damage"], pending=None, streak=0)
            db.add_event(slot_id, "BASELINE", "info", _public(new), obs)
            events = ["BASELINE"]
            if new["occupied"] and slot["expected_sku"] and new["sku"] and new["sku"] != slot["expected_sku"]:
                db.add_event(slot_id, "WRONG_LOCATION", "warn",
                             {"expected": slot["expected_sku"], "found": new["sku"]}, obs)
                events.append("WRONG_LOCATION")
            # Damage and staleness are *states*, not transitions. If a slot is first seen damaged there is no
            # "diff" to detect later, so record the flag now or it would never appear in the event log
            # (and queries like "which pallets look damaged?" would always answer "none").
            if new["occupied"] and new["damage"]:
                db.add_event(slot_id, "DAMAGE_FLAGGED", "warn", {"flags": new["damage"]}, obs)
                events.append("DAMAGE_FLAGGED")
            db.commit()
            return IngestResult("committed", obs, events)

        old = {"occupied": bool(state["occupied"]), "load_state": state["load_state"], "sku": state["sku"],
               "label_text": state["label_text"], "damage": _loads(state["damage_json"])}
        # An unreadable label on a pallet we already know is "no information", not "SKU removed".
        if new["occupied"] and old["occupied"] and new["sku"] is None:
            new["sku"], new["label_text"] = old["sku"], old["label_text"]

        if _comparable(new) == _comparable(old):
            obs = db.add_observation(slot_id, rjson, conf, "unchanged", None, image_ref)
            if state["pending_json"] is not None:
                db.set_pending(slot_id, None, 0)
            db.commit()
            return IngestResult("unchanged", obs)

        pending = _loads(state["pending_json"]) if state["pending_json"] else None
        streak = state["pending_streak"] + 1 if pending == _comparable(new) else 1
        if streak < self.k:
            obs = db.add_observation(slot_id, rjson, conf, "pending", None, image_ref)
            db.set_pending(slot_id, _comparable(new), streak)
            db.commit()
            return IngestResult("pending", obs)

        obs = db.add_observation(slot_id, rjson, conf, "committed", None, image_ref)
        events = self._diff_events(slot, old, new, obs)
        db.write_state(slot_id, occupied=new["occupied"], load_state=new["load_state"], sku=new["sku"],
                       label_text=new["label_text"], damage=new["damage"], pending=None, streak=0)
        db.commit()
        return IngestResult("committed", obs, events)

    def force_commit(self, slot_id: str, sig: dict, obs_id: int, actor: str | None = None) -> list[str]:
        """Apply ``sig`` as committed state immediately, bypassing the debounce.

        Used by the review/override path: a human has already made the decision, so waiting for
        ``commit_streak`` further frames would be wrong.  The event diff is the same as a normal
        commit so the slot timeline stays consistent.
        """
        db = self.db
        slot = db.conn.execute("SELECT * FROM slots WHERE slot_id=?", (slot_id,)).fetchone()
        if slot is None:
            raise KeyError(f"unknown slot {slot_id}")
        slot = dict(slot)
        state = db.get_state(slot_id)
        old = {"occupied": False, "load_state": None, "sku": None, "label_text": None, "damage": []}
        if state is not None:
            old = {"occupied": bool(state["occupied"]), "load_state": state["load_state"],
                   "sku": state["sku"], "label_text": state["label_text"],
                   "damage": _loads(state["damage_json"])}
        new = {"occupied": bool(sig.get("occupied")),
               "load_state": sig.get("load_state") if sig.get("occupied") else None,
               "sku": sig.get("sku") if sig.get("occupied") else None,
               "label_text": sig.get("label_text") if sig.get("occupied") else None,
               "damage": sorted(set(sig.get("damage") or [])) if sig.get("occupied") else []}
        # an unreadable label on a known pallet means "no information", not "SKU removed"
        if new["occupied"] and old["occupied"] and new["sku"] is None:
            new["sku"], new["label_text"] = old["sku"], old["label_text"]
        events = self._diff_events(slot, old, new, obs_id)
        db.write_state(slot_id, occupied=new["occupied"], load_state=new["load_state"], sku=new["sku"],
                       label_text=new["label_text"], damage=new["damage"], pending=None, streak=0)
        db.commit()
        return events

    # ---- diff ---------------------------------------------------------------------------
    def _diff_events(self, slot: dict, old: dict, new: dict, obs: int) -> list[str]:
        db, sid, out = self.db, slot["slot_id"], []

        def emit(type_, sev="info", **detail):
            db.add_event(sid, type_, sev, detail, obs); out.append(type_)

        if not old["occupied"] and new["occupied"]:
            emit("PALLET_PLACED", sku=new["sku"], load_state=new["load_state"])
        elif old["occupied"] and not new["occupied"]:
            emit("PALLET_REMOVED", sku=old["sku"])
        elif old["occupied"] and new["occupied"]:
            if old["sku"] != new["sku"]:
                emit("SKU_CHANGED", "warn", old=old["sku"], new=new["sku"])
            if old["load_state"] != new["load_state"]:
                emit("LOAD_STATE_CHANGED", old=old["load_state"], new=new["load_state"])
        added = sorted(set(new["damage"]) - set(old["damage"]))
        if new["occupied"] and added:
            emit("DAMAGE_FLAGGED", "warn", flags=added)
        if new["occupied"] and slot["expected_sku"] and new["sku"] and new["sku"] != slot["expected_sku"]:
            emit("WRONG_LOCATION", "warn", expected=slot["expected_sku"], found=new["sku"])
        return out


def _loads(s):
    import json
    return json.loads(s) if s else None


def _public(sig: dict) -> dict:
    return {k: sig[k] for k in ("occupied", "load_state", "sku")}
