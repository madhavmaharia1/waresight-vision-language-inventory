"""Module 2: inventory database (SQLite, stdlib only, local-first).

Holds the *committed* truth about every rack slot. The LLM never writes here directly:
tracker.py validates observations and decides what becomes state. The chat agent reads only.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Callable

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS cameras (
    camera_id   TEXT PRIMARY KEY,
    aisle       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS skus (
    sku  TEXT PRIMARY KEY,
    name TEXT NOT NULL
);

-- A slot is one pallet position. roi_* are normalised 0..1 crop bounds inside the camera frame.
CREATE TABLE IF NOT EXISTS slots (
    slot_id      TEXT PRIMARY KEY,
    camera_id    TEXT NOT NULL REFERENCES cameras(camera_id),
    aisle        TEXT NOT NULL,
    bay          INTEGER NOT NULL,
    level        INTEGER NOT NULL,
    roi_x0 REAL NOT NULL DEFAULT 0, roi_y0 REAL NOT NULL DEFAULT 0,
    roi_x1 REAL NOT NULL DEFAULT 1, roi_y1 REAL NOT NULL DEFAULT 1,
    expected_sku TEXT REFERENCES skus(sku),
    capacity     INTEGER NOT NULL DEFAULT 1 CHECK (capacity >= 1)
);

-- Committed state, one row per slot. pending_* implements debounce (see tracker.py).
CREATE TABLE IF NOT EXISTS slot_state (
    slot_id        TEXT PRIMARY KEY REFERENCES slots(slot_id),
    occupied       INTEGER NOT NULL CHECK (occupied IN (0,1)),
    load_state     TEXT,
    sku            TEXT,
    label_text     TEXT,
    damage_json    TEXT NOT NULL DEFAULT '[]',
    updated_at     TEXT NOT NULL,
    pending_json   TEXT,
    pending_streak INTEGER NOT NULL DEFAULT 0
);

-- Every model reading, kept for audit and for measuring model accuracy later.
CREATE TABLE IF NOT EXISTS observations (
    obs_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    slot_id       TEXT NOT NULL REFERENCES slots(slot_id),
    ts            TEXT NOT NULL,
    image_ref     TEXT,
    reading_json  TEXT NOT NULL,
    confidence    REAL NOT NULL,
    status        TEXT NOT NULL,          -- unchanged | pending | committed | review
    review_reason TEXT
);

CREATE TABLE IF NOT EXISTS events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ts          TEXT NOT NULL,
    slot_id     TEXT NOT NULL REFERENCES slots(slot_id),
    type        TEXT NOT NULL,
    severity    TEXT NOT NULL DEFAULT 'info',
    detail_json TEXT NOT NULL DEFAULT '{}',
    obs_id      INTEGER REFERENCES observations(obs_id)
);

CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_obs_slot ON observations(slot_id, ts);
CREATE INDEX IF NOT EXISTS idx_state_sku ON slot_state(sku);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class InventoryDB:
    def __init__(self, path: str = ":memory:", clock: Callable[[], str] = utcnow):
        # Background ingest jobs run on a worker thread; SQLite itself serialises writes.
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.RLock()
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.clock = clock

    def close(self) -> None:
        self.conn.close()

    # ---- master data -------------------------------------------------------------------
    def add_camera(self, camera_id: str, aisle: str, description: str = "") -> None:
        # explicit columns + upsert: keeps working after migrations add columns, and never wipes zone_id etc.
        self.conn.execute(
            """INSERT INTO cameras(camera_id, aisle, description) VALUES (?,?,?)
               ON CONFLICT(camera_id) DO UPDATE SET aisle=excluded.aisle, description=excluded.description""",
            (camera_id, aisle, description))
        self.conn.commit()

    def upsert_sku(self, sku: str, name: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO skus VALUES (?,?)", (sku.upper(), name))
        self.conn.commit()

    def sku_exists(self, sku: str) -> bool:
        return self.conn.execute("SELECT 1 FROM skus WHERE sku=?", (sku.upper(),)).fetchone() is not None

    def sku_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM skus").fetchone()[0]

    def add_slot(self, slot_id: str, camera_id: str, aisle: str, bay: int, level: int,
                 roi: tuple[float, float, float, float] = (0, 0, 1, 1),
                 expected_sku: str | None = None, capacity: int = 1) -> None:
        self.conn.execute(
            """INSERT INTO slots(slot_id, camera_id, aisle, bay, level, roi_x0, roi_y0, roi_x1, roi_y1, expected_sku, capacity)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(slot_id) DO UPDATE SET camera_id=excluded.camera_id, aisle=excluded.aisle, bay=excluded.bay,
                 level=excluded.level, roi_x0=excluded.roi_x0, roi_y0=excluded.roi_y0, roi_x1=excluded.roi_x1,
                 roi_y1=excluded.roi_y1, expected_sku=excluded.expected_sku, capacity=excluded.capacity""",
            (slot_id, camera_id, aisle, bay, level, *roi, expected_sku.upper() if expected_sku else None, capacity),
        )
        self.conn.commit()

    def slots_for_camera(self, camera_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM slots WHERE camera_id=? ORDER BY bay, level", (camera_id,))
        return [dict(r) for r in rows]

    # ---- state / observations / events (written by tracker only) -----------------------
    def get_state(self, slot_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM slot_state WHERE slot_id=?", (slot_id,)).fetchone()
        return dict(r) if r else None

    def write_state(self, slot_id: str, *, occupied: bool, load_state: str | None, sku: str | None,
                    label_text: str | None, damage: list[str], pending: dict | None, streak: int) -> None:
        self.conn.execute(
            """INSERT INTO slot_state(slot_id,occupied,load_state,sku,label_text,damage_json,updated_at,pending_json,pending_streak)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(slot_id) DO UPDATE SET occupied=excluded.occupied, load_state=excluded.load_state,
                 sku=excluded.sku, label_text=excluded.label_text, damage_json=excluded.damage_json,
                 updated_at=excluded.updated_at, pending_json=excluded.pending_json,
                 pending_streak=excluded.pending_streak""",
            (slot_id, int(occupied), load_state, sku, label_text, json.dumps(sorted(damage)),
             self.clock(), json.dumps(pending) if pending is not None else None, streak),
        )

    def set_pending(self, slot_id: str, pending: dict | None, streak: int) -> None:
        self.conn.execute("UPDATE slot_state SET pending_json=?, pending_streak=? WHERE slot_id=?",
                          (json.dumps(pending) if pending is not None else None, streak, slot_id))

    def bump_review_sighting(self, obs_id: int, reading_json: str, confidence: float) -> None:
        """Fold a repeat sighting into an open review item.

        Keeps the newest reading and the number of frames that support it, so a reviewer can see
        "seen 5 times over 30 min" rather than five separate identical rows. Requires the
        review_sightings / last_seen_at columns added by the frontend migration; without them this is a no-op.
        """
        columns = {r[1] for r in self.conn.execute("PRAGMA table_info(observations)")}
        if "review_sightings" not in columns:
            return
        self.conn.execute(
            "UPDATE observations SET review_sightings=COALESCE(review_sightings,1)+1, "
            "last_seen_at=?, reading_json=?, confidence=MAX(confidence, ?) WHERE obs_id=?",
            (self.clock(), reading_json, confidence, obs_id))

    def add_observation(self, slot_id: str, reading_json: str, confidence: float, status: str,
                        review_reason: str | None = None, image_ref: str | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO observations(slot_id,ts,image_ref,reading_json,confidence,status,review_reason) VALUES (?,?,?,?,?,?,?)",
            (slot_id, self.clock(), image_ref, reading_json, confidence, status, review_reason),
        )
        return cur.lastrowid

    def add_event(self, slot_id: str, type_: str, severity: str = "info",
                  detail: dict[str, Any] | None = None, obs_id: int | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO events(ts,slot_id,type,severity,detail_json,obs_id) VALUES (?,?,?,?,?,?)",
            (self.clock(), slot_id, type_, severity, json.dumps(detail or {}), obs_id),
        )
        return cur.lastrowid

    def commit(self) -> None:
        self.conn.commit()

    # ---- read queries (also exposed to the chat agent as tools) ------------------------
    def get_slot(self, slot_id: str) -> dict | None:
        r = self.conn.execute(
            """SELECT s.slot_id, s.aisle, s.bay, s.level, s.expected_sku, st.occupied, st.load_state,
                      st.sku, st.label_text, st.damage_json, st.updated_at
               FROM slots s LEFT JOIN slot_state st USING(slot_id) WHERE s.slot_id=?""", (slot_id,)).fetchone()
        return _slot_row(r) if r else None

    def list_slots(self, aisle: str | None = None, occupied: bool | None = None, limit: int = 50) -> list[dict]:
        q = """SELECT s.slot_id, s.aisle, s.bay, s.level, s.expected_sku, st.occupied, st.load_state,
                      st.sku, st.label_text, st.damage_json, st.updated_at
               FROM slots s LEFT JOIN slot_state st USING(slot_id) WHERE 1=1"""
        args: list[Any] = []
        if aisle:
            q += " AND s.aisle=?"; args.append(aisle)
        if occupied is not None:
            q += " AND st.occupied=?"; args.append(int(occupied))
        q += " ORDER BY s.aisle, s.bay, s.level LIMIT ?"
        args.append(min(limit, 200))
        return [_slot_row(r) for r in self.conn.execute(q, args)]

    def find_damaged(self, aisle: str | None = None, flag: str | None = None,
                     limit: int = 50) -> list[dict]:
        """Occupied slots whose latest committed reading carries damage flags."""
        q = """SELECT s.slot_id, s.aisle, s.bay, s.level, s.expected_sku, st.occupied, st.load_state,
                      st.sku, st.label_text, st.damage_json, st.updated_at
               FROM slot_state st JOIN slots s USING(slot_id)
               WHERE st.occupied=1 AND st.damage_json!='[]'"""
        args: list[Any] = []
        if aisle:
            q += " AND s.aisle=?"; args.append(aisle)
        q += " ORDER BY s.aisle, s.bay, s.level LIMIT ?"
        args.append(min(limit, 200))
        out = [_slot_row(r) for r in self.conn.execute(q, args)]
        # The flags are stored as a JSON array; compare in Python so one flag matches exactly.
        if flag:
            out = [s for s in out if flag in s["damage"]]
        return out

    def find_unlabelled(self, aisle: str | None = None, load_state: str | None = None,
                        limit: int = 100) -> list[dict]:
        """Occupied slots whose pallet has no SKU label.

        A null sku on an occupied slot means "no SKU was read". "occupied" covers empty pallets too, so
        results are grouped by load_state: a bare pallet has no cartons to label and never has a SKU,
        which is not a finding. An unlabelled *loaded* pallet is the condition worth reporting.

        Damage is unrelated and must not be used to answer a labelling question.
        """
        q = """SELECT s.slot_id, s.aisle, s.bay, s.level, s.expected_sku, st.occupied, st.load_state,
                      st.sku, st.label_text, st.damage_json, st.updated_at
               FROM slot_state st JOIN slots s USING(slot_id)
               WHERE st.occupied=1 AND (st.sku IS NULL OR st.sku='')"""
        args: list[Any] = []
        if aisle:
            q += " AND s.aisle=?"; args.append(aisle)
        if load_state:
            q += " AND st.load_state=?"; args.append(load_state)
        q += " ORDER BY s.aisle, s.bay, s.level LIMIT ?"
        args.append(min(limit, 200))
        return [_slot_row(r) for r in self.conn.execute(q, args)]

    def find_sku(self, sku: str) -> list[dict]:
        rows = self.conn.execute(
            """SELECT s.slot_id, s.aisle, s.bay, s.level, s.expected_sku, st.occupied, st.load_state,
                      st.sku, st.label_text, st.damage_json, st.updated_at
               FROM slot_state st JOIN slots s USING(slot_id) WHERE st.sku=? AND st.occupied=1
               ORDER BY s.aisle, s.bay, s.level""", (sku.upper(),))
        return [_slot_row(r) for r in rows]

    def recent_events(self, limit: int = 20, type_: str | None = None, slot_id: str | None = None) -> list[dict]:
        q, args = "SELECT * FROM events WHERE 1=1", []
        if type_:
            q += " AND type=?"; args.append(type_)
        if slot_id:
            q += " AND slot_id=?"; args.append(slot_id)
        q += " ORDER BY event_id DESC LIMIT ?"; args.append(min(limit, 100))
        out = []
        for r in self.conn.execute(q, args):
            d = dict(r); d["detail"] = json.loads(d.pop("detail_json")); out.append(d)
        return out

    def review_queue(self, limit: int = 20) -> list[dict]:
        """Open review items only: a resolved item is not work, and the agent must not report it as such."""
        columns = {r[1] for r in self.conn.execute("PRAGMA table_info(observations)")}
        sightings = "COALESCE(o.review_sightings, 1)" if "review_sightings" in columns else "1"
        if self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                             "AND name='review_resolutions'").fetchone():
            q = f"""SELECT o.obs_id, o.slot_id, o.ts, o.confidence, o.review_reason,
                           {sightings} AS sightings
                    FROM observations o LEFT JOIN review_resolutions r USING(obs_id)
                    WHERE o.status='review' AND r.obs_id IS NULL
                    ORDER BY o.obs_id DESC LIMIT ?"""
        else:  # bare schema: nothing has been resolved yet
            q = f"""SELECT o.obs_id, o.slot_id, o.ts, o.confidence, o.review_reason,
                           {sightings} AS sightings
                    FROM observations o WHERE o.status='review'
                    ORDER BY o.obs_id DESC LIMIT ?"""
        rows = self.conn.execute(q, (min(limit, 100),))
        return [dict(r) for r in rows]

    def summary(self) -> dict:
        c = self.conn
        total = c.execute("SELECT COUNT(*) FROM slots").fetchone()[0]
        occ = c.execute("SELECT COUNT(*) FROM slot_state WHERE occupied=1").fetchone()[0]
        unknown = total - c.execute("SELECT COUNT(*) FROM slot_state").fetchone()[0]
        damaged = c.execute("SELECT COUNT(*) FROM slot_state WHERE occupied=1 AND damage_json!='[]'").fetchone()[0]
        per_aisle = [dict(r) for r in c.execute(
            """SELECT s.aisle, COUNT(*) AS slots,
                      SUM(CASE WHEN st.occupied=1 THEN 1 ELSE 0 END) AS occupied,
                      SUM(CASE WHEN st.slot_id IS NULL THEN 1 ELSE 0 END) AS not_yet_observed
               FROM slots s LEFT JOIN slot_state st USING(slot_id) GROUP BY s.aisle ORDER BY s.aisle""")]
        pending_review = c.execute("SELECT COUNT(*) FROM observations WHERE status='review'").fetchone()[0]
        return {"total_slots": total, "occupied": occ, "empty": total - unknown - occ,
                "not_yet_observed": unknown, "occupied_with_damage": damaged,
                "observations_in_review_queue": pending_review, "per_aisle": per_aisle}

    # ---- frontend repository helpers ---------------------------------------------------
    def list_cameras(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM cameras ORDER BY camera_id")]

    def get_camera(self, camera_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM cameras WHERE camera_id=?", (camera_id,)).fetchone()
        return dict(r) if r else None

    def update_camera(self, camera_id: str, **fields: Any) -> None:
        allowed = {k: v for k, v in fields.items() if k in {
            "zone_id", "description", "source_type", "source_url", "poll_interval_s"}}
        if not allowed:
            return
        sets = ", ".join(f"{k}=?" for k in allowed)
        self.conn.execute(f"UPDATE cameras SET {sets} WHERE camera_id=?",
                          (*allowed.values(), camera_id))
        self.conn.commit()

    def list_skus(self, q: str | None = None) -> list[dict]:
        sql, args = "SELECT sku, name FROM skus", []
        if q:
            sql += " WHERE sku LIKE ? OR name LIKE ?"
            args = [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY sku"
        return [dict(r) for r in self.conn.execute(sql, args)]

    def get_sku(self, sku: str) -> dict | None:
        r = self.conn.execute("SELECT sku, name FROM skus WHERE sku=?", (sku.upper(),)).fetchone()
        return dict(r) if r else None

    def delete_sku(self, sku: str) -> bool:
        used = self.conn.execute("SELECT 1 FROM slot_state WHERE sku=? AND occupied=1", (sku.upper(),)).fetchone()
        expected = self.conn.execute("SELECT 1 FROM slots WHERE expected_sku=?", (sku.upper(),)).fetchone()
        if used or expected:
            return False
        self.conn.execute("DELETE FROM skus WHERE sku=?", (sku.upper(),))
        self.conn.commit()
        return True

    def list_observations(self, slot_id: str | None = None, status: str | None = None,
                          before_id: int | None = None, limit: int = 50) -> list[dict]:
        q, args = "SELECT * FROM observations WHERE 1=1", []
        if slot_id:
            q += " AND slot_id=?"; args.append(slot_id)
        if status:
            q += " AND status=?"; args.append(status)
        if before_id is not None:
            q += " AND obs_id<?"; args.append(before_id)
        q += " ORDER BY obs_id DESC LIMIT ?"; args.append(min(max(limit, 1), 200))
        return [dict(r) for r in self.conn.execute(q, args)]

    def get_observation(self, obs_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM observations WHERE obs_id=?", (obs_id,)).fetchone()
        return dict(r) if r else None

    def update_observation_meta(self, obs_id: int, *, frame_id: int | None = None,
                                crop_path: str | None = None, latency_s: float | None = None,
                                attempts: int | None = None, model: str | None = None,
                                simulated: bool | None = None, job_id: str | None = None) -> None:
        # The base schema (used by the CLI tests) predates these columns. Only write the ones that
        # exist so process_frame stays usable before the frontend migration is applied.
        columns = {r[1] for r in self.conn.execute("PRAGMA table_info(observations)")}
        values = {
            "frame_id": frame_id, "crop_path": crop_path, "latency_s": latency_s,
            "attempts": attempts, "model": model,
            "simulated": None if simulated is None else int(simulated), "job_id": job_id,
        }
        present = {k: v for k, v in values.items() if k in columns}
        if not present:
            return
        sets = ", ".join(f"{k}=COALESCE(?,{k})" for k in present)
        self.conn.execute(f"UPDATE observations SET {sets} WHERE obs_id=?",
                          (*present.values(), obs_id))
        self.conn.commit()

    def list_events(self, *, type_: str | None = None, severity: str | None = None,
                    slot_id: str | None = None, before_id: int | None = None,
                    limit: int = 50) -> list[dict]:
        q, args = "SELECT * FROM events WHERE 1=1", []
        if type_:
            q += " AND type=?"; args.append(type_)
        if severity:
            q += " AND severity=?"; args.append(severity)
        if slot_id:
            q += " AND slot_id=?"; args.append(slot_id)
        if before_id is not None:
            q += " AND event_id<?"; args.append(before_id)
        q += " ORDER BY event_id DESC LIMIT ?"; args.append(min(max(limit, 1), 200))
        out = []
        for r in self.conn.execute(q, args):
            d = dict(r); d["detail"] = json.loads(d.pop("detail_json")); out.append(d)
        return out

    def get_event(self, event_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
        if not r:
            return None
        d = dict(r); d["detail"] = json.loads(d.pop("detail_json")); return d

    def add_frame(self, camera_id: str, path: str, width: int | None, height: int | None,
                  source: str = "upload", simulated: bool = False) -> int:
        cur = self.conn.execute(
            "INSERT INTO frames(camera_id,ts,path,width,height,source,simulated) VALUES (?,?,?,?,?,?,?)",
            (camera_id, self.clock(), path, width, height, source, int(simulated)))
        self.conn.commit()
        return cur.lastrowid

    def get_frame(self, frame_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM frames WHERE frame_id=?", (frame_id,)).fetchone()
        return dict(r) if r else None

    def latest_frame(self, camera_id: str) -> dict | None:
        r = self.conn.execute(
            "SELECT * FROM frames WHERE camera_id=? ORDER BY frame_id DESC LIMIT 1", (camera_id,)).fetchone()
        return dict(r) if r else None

    def add_job(self, job_id: str, kind: str, camera_id: str | None, status: str,
                created_by: str | None, summary: dict | None = None) -> None:
        self.conn.execute(
            """INSERT INTO jobs(job_id,kind,camera_id,status,created_by,created_at,summary_json)
               VALUES (?,?,?,?,?,?,?)""",
            (job_id, kind, camera_id, status, created_by, self.clock(), json.dumps(summary or {})))
        self.conn.commit()

    def update_job(self, job_id: str, *, status: str | None = None, summary: dict | None = None,
                   finished: bool = False) -> None:
        row = self.conn.execute("SELECT summary_json FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            return
        current = json.loads(row[0]) if row[0] else {}
        if summary is not None:
            current.update(summary)
        sets, args = ["summary_json=?"], [json.dumps(current)]
        if status:
            sets.append("status=?"); args.append(status)
        if finished:
            sets.append("finished_at=?"); args.append(self.clock())
        args.append(job_id)
        self.conn.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE job_id=?", args)
        self.conn.commit()

    def get_job(self, job_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if not r:
            return None
        d = dict(r); d["summary"] = json.loads(d.pop("summary_json") or "{}"); return d

    def list_jobs(self, status: str | None = None, before: str | None = None, limit: int = 50) -> list[dict]:
        q, args = "SELECT * FROM jobs WHERE 1=1", []
        if status:
            q += " AND status=?"; args.append(status)
        if before:
            q += " AND created_at<?"; args.append(before)
        q += " ORDER BY created_at DESC, job_id DESC LIMIT ?"; args.append(min(max(limit, 1), 200))
        out = []
        for r in self.conn.execute(q, args):
            d = dict(r); d["summary"] = json.loads(d.pop("summary_json") or "{}"); out.append(d)
        return out

    def add_review_resolution(self, obs_id: int, decision: str, edits: dict | None,
                              note: str | None, resolved_by: str) -> None:
        self.conn.execute(
            "INSERT INTO review_resolutions(obs_id,decision,edits_json,note,resolved_by,resolved_at) VALUES (?,?,?,?,?,?)",
            (obs_id, decision, json.dumps(edits) if edits is not None else None, note, resolved_by, self.clock()))
        self.conn.commit()

    def get_review_resolution(self, obs_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM review_resolutions WHERE obs_id=?", (obs_id,)).fetchone()
        if not r:
            return None
        d = dict(r); d["edits"] = json.loads(d.pop("edits_json")) if d.get("edits_json") else None
        return d

    def add_audit_log(self, actor: str, action: str, target: str | None = None,
                      detail: dict | None = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO audit_log(ts,actor,action,target,detail_json) VALUES (?,?,?,?,?)",
            (self.clock(), actor, action, target, json.dumps(detail or {})))
        self.conn.commit()
        return cur.lastrowid

    def list_audit_log(self, *, actor: str | None = None, action: str | None = None,
                       before_id: int | None = None, limit: int = 50) -> list[dict]:
        q, args = "SELECT * FROM audit_log WHERE 1=1", []
        if actor:
            q += " AND actor=?"; args.append(actor)
        if action:
            q += " AND action=?"; args.append(action)
        if before_id is not None:
            q += " AND id<?"; args.append(before_id)
        q += " ORDER BY id DESC LIMIT ?"; args.append(min(max(limit, 1), 200))
        out = []
        for r in self.conn.execute(q, args):
            d = dict(r); d["detail"] = json.loads(d.pop("detail_json") or "{}"); out.append(d)
        return out

    # ---- settings ---------------------------------------------------------------------
    def get_setting(self, key: str) -> Any:
        r = self.conn.execute("SELECT value_json FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else None

    def set_setting(self, key: str, value: Any, updated_by: str | None = None) -> None:
        self.conn.execute(
            """INSERT INTO settings(key,value_json,updated_at,updated_by) VALUES (?,?,?,?)
               ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,
                 updated_at=excluded.updated_at, updated_by=excluded.updated_by""",
            (key, json.dumps(value), self.clock(), updated_by))
        self.conn.commit()

    def all_settings(self) -> dict:
        return {r[0]: json.loads(r[1]) for r in self.conn.execute("SELECT key,value_json FROM settings")}

    # ---- zones ------------------------------------------------------------------------
    def list_zones(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM zones ORDER BY zone_id")]

    def get_zone(self, zone_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM zones WHERE zone_id=?", (zone_id,)).fetchone()
        return dict(r) if r else None

    def add_zone(self, zone_id: str, name: str, description: str, grid_rows: int, grid_cols: int) -> None:
        self.conn.execute(
            "INSERT INTO zones(zone_id,name,description,grid_rows,grid_cols,created_at) VALUES (?,?,?,?,?,?)",
            (zone_id, name, description, grid_rows, grid_cols, self.clock()))
        self.conn.commit()

    def update_zone(self, zone_id: str, **fields: Any) -> None:
        allowed = {k: v for k, v in fields.items() if k in {"name", "description", "grid_rows", "grid_cols"}}
        if not allowed:
            return
        sets = ", ".join(f"{k}=?" for k in allowed)
        self.conn.execute(f"UPDATE zones SET {sets} WHERE zone_id=?", (*allowed.values(), zone_id))
        self.conn.commit()

    def delete_zone(self, zone_id: str) -> bool:
        n = self.conn.execute("SELECT COUNT(*) FROM slots s JOIN cameras c USING(camera_id) WHERE c.zone_id=?",
                              (zone_id,)).fetchone()[0]
        if n:
            return False
        self.conn.execute("DELETE FROM zones WHERE zone_id=?", (zone_id,))
        self.conn.commit()
        return True

    # ---- identity ---------------------------------------------------------------------
    def add_user(self, user_id: str, username: str, password_hash: str, role: str,
                 disabled: bool = False) -> None:
        self.conn.execute(
            "INSERT INTO users(user_id,username,password_hash,role,disabled,created_at) VALUES (?,?,?,?,?,?)",
            (user_id, username, password_hash, role, int(disabled), self.clock()))
        self.conn.commit()

    def get_user_by_username(self, username: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
        return dict(r) if r else None

    def get_user(self, user_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM users WHERE user_id=?", (user_id,)).fetchone()
        return dict(r) if r else None

    def list_users(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM users ORDER BY created_at, user_id")]

    def update_user(self, user_id: str, **fields: Any) -> None:
        allowed = {k: v for k, v in fields.items() if k in {"role", "disabled", "password_hash"}}
        if not allowed:
            return
        sets = ", ".join(f"{k}=?" for k in allowed)
        self.conn.execute(f"UPDATE users SET {sets} WHERE user_id=?", (*allowed.values(), user_id))
        self.conn.commit()

    def add_session(self, session_id: str, user_id: str, csrf_token: str, expires_at: str) -> None:
        self.conn.execute(
            "INSERT INTO sessions(session_id,user_id,csrf_token,created_at,expires_at) VALUES (?,?,?,?,?)",
            (session_id, user_id, csrf_token, self.clock(), expires_at))
        self.conn.commit()

    def get_session(self, session_id: str) -> dict | None:
        r = self.conn.execute("SELECT * FROM sessions WHERE session_id=?", (session_id,)).fetchone()
        return dict(r) if r else None

    def delete_session(self, session_id: str) -> None:
        self.conn.execute("DELETE FROM sessions WHERE session_id=?", (session_id,))
        self.conn.commit()

    def find_api_key(self, key_hash: str) -> dict | None:
        r = self.conn.execute(
            "SELECT * FROM api_keys WHERE key_hash=? AND revoked_at IS NULL", (key_hash,)).fetchone()
        return dict(r) if r else None

    def touch_api_key(self, key_id: str) -> None:
        self.conn.execute("UPDATE api_keys SET last_used_at=? WHERE key_id=?", (self.clock(), key_id))
        self.conn.commit()


def _slot_row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["occupied"] = None if d["occupied"] is None else bool(d["occupied"])
    d["damage"] = json.loads(d.pop("damage_json")) if d.get("damage_json") else []
    return d
