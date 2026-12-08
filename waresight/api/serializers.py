"""Response serializers.

Field names and shapes mirror ``docs/frontend/tools/make_fixtures.py`` exactly; that file is the
reference implementation the frontend fixtures were validated against.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from ..db import InventoryDB

EVENT_TYPES = {"BASELINE", "PALLET_PLACED", "PALLET_REMOVED", "SKU_CHANGED", "LOAD_STATE_CHANGED",
               "DAMAGE_FLAGGED", "WRONG_LOCATION", "NEEDS_REVIEW", "READ_FAILED",
               "REVIEW_RESOLVED", "MANUAL_OVERRIDE"}
METRIC_UNITS = {
    "occupied_slots": "slots", "events": "events", "review_items": "items",
    "read_failures": "failures", "read_latency_p50": "s", "read_latency_p95": "s",
    "parse_retries": "attempts",
}
_BUCKETS = {"5m": timedelta(minutes=5), "1h": timedelta(hours=1), "1d": timedelta(days=1)}


def iso(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, TypeError):
        return str(value)


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


class Serializer:
    def __init__(self, db: InventoryDB, settings: dict, now: datetime | None = None):
        self.db = db
        self.settings = settings
        self.commit_streak = int(settings.get("commit_streak", 2))
        self.stale_after_s = int(settings.get("stale_after_s", 1800))
        self.mock_mode = bool(settings.get("mock_mode", False))
        self.now = now or datetime.now(timezone.utc)
        self._open = self.open_review_ids()

    # ---- review helpers ----------------------------------------------------------------
    def open_review_ids(self) -> set[int]:
        rows = self.db.conn.execute(
            """SELECT o.obs_id FROM observations o LEFT JOIN review_resolutions r USING(obs_id)
               WHERE o.status='review' AND r.obs_id IS NULL""")
        return {r[0] for r in rows}

    def refresh_review(self) -> None:
        self._open = self.open_review_ids()

    # ---- state / slots -----------------------------------------------------------------
    def state(self, slot_id: str) -> dict:
        st = self.db.get_state(slot_id)
        if not st:
            return {"status": "unknown", "load_state": None, "sku": None, "sku_name": None,
                    "label_text": None, "damage": [], "updated_at": None, "pending": None,
                    "pending_streak": 0, "commit_streak_required": self.commit_streak}
        pend = json.loads(st["pending_json"]) if st["pending_json"] else None
        pending = None
        if pend:
            pending = {"occupied": bool(pend["occupied"]), "load_state": pend.get("load_state"),
                       "sku": pend.get("sku"), "damage": pend.get("damage") or []}
        sku = st["sku"]
        name = self.db.get_sku(sku)["name"] if sku and self.db.get_sku(sku) else None
        return {
            "status": "occupied" if st["occupied"] else "empty",
            "load_state": st["load_state"], "sku": sku, "sku_name": name,
            "label_text": st["label_text"], "damage": json.loads(st["damage_json"] or "[]"),
            "updated_at": iso(st["updated_at"]), "pending": pending,
            "pending_streak": st["pending_streak"],
            "commit_streak_required": self.commit_streak,
        }

    def _slot_row(self, slot_id: str) -> dict | None:
        r = self.db.conn.execute(
            """SELECT s.*, c.zone_id FROM slots s JOIN cameras c USING(camera_id)
               WHERE s.slot_id=?""", (slot_id,)).fetchone()
        return dict(r) if r else None

    def slot(self, slot_id: str) -> dict | None:
        s = self._slot_row(slot_id)
        if not s:
            return None
        st = self.state(slot_id)
        last = self.db.conn.execute(
            "SELECT * FROM observations WHERE slot_id=? ORDER BY obs_id DESC LIMIT 1",
            (slot_id,)).fetchone()
        updated = _parse(st["updated_at"])
        age = (self.now - updated).total_seconds() if updated else None
        has_open = bool(self.db.conn.execute(
            """SELECT 1 FROM observations o LEFT JOIN review_resolutions r USING(obs_id)
               WHERE o.slot_id=? AND o.status='review' AND r.obs_id IS NULL LIMIT 1""",
            (slot_id,)).fetchone())
        flags = {
            "stale": bool(age is not None and age > self.stale_after_s),
            "damaged": st["status"] == "occupied" and bool(st["damage"]),
            "wrong_location": bool(st["status"] == "occupied" and st["sku"]
                                   and s["expected_sku"] and st["sku"] != s["expected_sku"]),
            "needs_review": has_open,
        }
        last_obs = None
        if last:
            last_obs = {"obs_id": last["obs_id"], "ts": iso(last["ts"]), "status": last["status"],
                        "confidence": last["confidence"],
                        "image_url": f"/api/v1/observations/{last['obs_id']}/image"}
        return {
            "slot_id": slot_id, "zone_id": s["zone_id"], "camera_id": s["camera_id"],
            "aisle": s["aisle"], "bay": s["bay"], "level": s["level"],
            "grid_row": s["grid_row"], "grid_col": s["grid_col"],
            "roi": {"x0": s["roi_x0"], "y0": s["roi_y0"], "x1": s["roi_x1"], "y1": s["roi_y1"]},
            "expected_sku": s["expected_sku"], "capacity": s["capacity"],
            "state": st, "flags": flags, "last_observation": last_obs,
        }

    def all_slots(self) -> list[dict]:
        rows = self.db.conn.execute(
            "SELECT slot_id FROM slots ORDER BY aisle, bay, level").fetchall()
        return [self.slot(r[0]) for r in rows]

    def counts(self, slots: list[dict]) -> dict:
        c = {"total": len(slots), "occupied": 0, "empty": 0, "unknown": 0,
             "damaged": 0, "needs_review": 0, "wrong_location": 0, "stale": 0}
        for s in slots:
            c[s["state"]["status"]] += 1
            for k in ("damaged", "needs_review", "wrong_location", "stale"):
                c[k] += int(s["flags"][k])
        return c

    # ---- zones / cameras ---------------------------------------------------------------
    def zone(self, zone_id: str) -> dict | None:
        z = self.db.get_zone(zone_id)
        if not z:
            return None
        rows = self.db.conn.execute(
            """SELECT s.slot_id FROM slots s JOIN cameras c USING(camera_id)
               WHERE c.zone_id=? ORDER BY s.grid_row, s.grid_col""", (zone_id,)).fetchall()
        slots = [self.slot(r[0]) for r in rows]
        cameras = self.db.conn.execute(
            "SELECT camera_id FROM cameras WHERE zone_id=? ORDER BY camera_id", (zone_id,)).fetchall()
        cam_ids = [r[0] for r in cameras]
        last = self.db.conn.execute(
            """SELECT MAX(f.ts) FROM frames f JOIN cameras c USING(camera_id) WHERE c.zone_id=?""",
            (zone_id,)).fetchone()[0]
        if last is None:
            last = self.db.conn.execute(
                """SELECT MAX(o.ts) FROM observations o JOIN slots s USING(slot_id)
                   JOIN cameras c USING(camera_id) WHERE c.zone_id=?""", (zone_id,)).fetchone()[0]
        return {
            "zone_id": z["zone_id"], "name": z["name"], "description": z["description"],
            "grid_rows": z["grid_rows"], "grid_cols": z["grid_cols"], "camera_ids": cam_ids,
            "counts": self.counts(slots), "last_frame_at": iso(last),
            "latest_frame_url": f"/api/v1/cameras/{cam_ids[0]}/frame" if cam_ids else None,
        }

    def zone_detail(self, zone_id: str) -> dict | None:
        z = self.zone(zone_id)
        if not z:
            return None
        rows = self.db.conn.execute(
            """SELECT s.slot_id FROM slots s JOIN cameras c USING(camera_id)
               WHERE c.zone_id=? ORDER BY s.grid_row, s.grid_col""", (zone_id,)).fetchall()
        cams = self.db.conn.execute(
            "SELECT camera_id FROM cameras WHERE zone_id=? ORDER BY camera_id", (zone_id,)).fetchall()
        return {"zone": z, "cameras": [self.camera(r[0]) for r in cams],
                "slots": [self.slot(r[0]) for r in rows]}

    def _rois_etag(self, camera_id: str) -> str:
        import hashlib
        rows = self.db.conn.execute(
            """SELECT slot_id, roi_x0, roi_y0, roi_x1, roi_y1, grid_row, grid_col
               FROM slots WHERE camera_id=? ORDER BY slot_id""", (camera_id,)).fetchall()
        raw = json.dumps([list(r) for r in rows], sort_keys=True)
        return f'"{camera_id}-{hashlib.sha256(raw.encode()).hexdigest()[:12]}"'

    def camera(self, camera_id: str) -> dict | None:
        r = self.db.get_camera(camera_id)
        if not r:
            return None
        frame = self.db.latest_frame(camera_id)
        last = frame["ts"] if frame else None
        if last is None:
            last = self.db.conn.execute(
                "SELECT MAX(ts) FROM observations WHERE slot_id IN (SELECT slot_id FROM slots WHERE camera_id=?)",
                (camera_id,)).fetchone()[0]
        count = self.db.conn.execute(
            "SELECT COUNT(*) FROM slots WHERE camera_id=?", (camera_id,)).fetchone()[0]
        return {
            "camera_id": r["camera_id"], "zone_id": r["zone_id"], "aisle": r["aisle"],
            "description": r["description"], "source_type": r["source_type"],
            "source_url": r["source_url"], "poll_interval_s": r["poll_interval_s"],
            "latest_frame_url": f"/api/v1/cameras/{camera_id}/frame",
            "last_frame_at": iso(last), "slot_count": count,
            "rois_etag": self._rois_etag(camera_id),
        }

    # ---- events / observations / review ------------------------------------------------
    def event(self, row: dict) -> dict:
        zone = self.db.conn.execute(
            """SELECT c.zone_id FROM slots s JOIN cameras c USING(camera_id) WHERE s.slot_id=?""",
            (row["slot_id"],)).fetchone()
        simulated = self.mock_mode
        if row.get("obs_id"):
            o = self.db.conn.execute(
                "SELECT simulated FROM observations WHERE obs_id=?", (row["obs_id"],)).fetchone()
            if o is not None:
                simulated = bool(o[0])
        detail = row.get("detail")
        if detail is None:
            detail = json.loads(row.get("detail_json") or "{}")
        return {"event_id": row["event_id"], "ts": iso(row["ts"]), "slot_id": row["slot_id"],
                "zone_id": zone[0] if zone else None, "type": row["type"],
                "severity": row["severity"], "detail": detail, "obs_id": row["obs_id"],
                "simulated": simulated}

    def observation(self, row: dict) -> dict:
        res = self.db.get_review_resolution(row["obs_id"])
        resolution = None
        if res:
            resolution = {"obs_id": res["obs_id"], "decision": res["decision"],
                          "edits": res["edits"], "note": res["note"],
                          "resolved_by": res["resolved_by"], "resolved_at": iso(res["resolved_at"])}
        return {
            "obs_id": row["obs_id"], "slot_id": row["slot_id"], "ts": iso(row["ts"]),
            "status": row["status"], "confidence": row["confidence"],
            "review_reason": row["review_reason"],
            "reading": json.loads(row["reading_json"]),
            "image_url": f"/api/v1/observations/{row['obs_id']}/image",
            "frame_id": row.get("frame_id"), "latency_s": row.get("latency_s"),
            "attempts": row.get("attempts"), "model": row.get("model"),
            "simulated": bool(row.get("simulated")), "job_id": row.get("job_id"),
            "resolution": resolution,
        }

    def review(self, row: dict) -> dict:
        zone = self.db.conn.execute(
            """SELECT c.zone_id FROM slots s JOIN cameras c USING(camera_id) WHERE s.slot_id=?""",
            (row["slot_id"],)).fetchone()
        expected = self.db.conn.execute(
            "SELECT expected_sku FROM slots WHERE slot_id=?", (row["slot_id"],)).fetchone()
        return {
            "obs_id": row["obs_id"], "slot_id": row["slot_id"],
            "zone_id": zone[0] if zone else None, "ts": iso(row["ts"]),
            "reason": row["review_reason"], "confidence": row["confidence"],
            "reading": json.loads(row["reading_json"]),
            "image_url": f"/api/v1/observations/{row['obs_id']}/image",
            "current_state": self.state(row["slot_id"]),
            "expected_sku": expected[0] if expected else None,
            # Repeated sightings of the same problem are one item, not one row per frame.
            "sightings": row.get("review_sightings") or 1,
            "last_seen_at": iso(row["last_seen_at"]) if row.get("last_seen_at") else iso(row["ts"]),
            "simulated": bool(row.get("simulated", self.mock_mode)),
        }

    # ---- skus / summary ----------------------------------------------------------------
    def sku(self, row: dict) -> dict:
        slots = self.db.conn.execute(
            """SELECT COUNT(*) FROM slot_state st WHERE st.sku=? AND st.occupied=1""",
            (row["sku"],)).fetchone()[0]
        return {"sku": row["sku"], "name": row["name"], "pallets_on_hand": slots,
                "locations": slots}

    def sku_locations(self, sku: str) -> dict | None:
        row = self.db.get_sku(sku)
        if not row:
            return None
        slots = self.db.conn.execute(
            """SELECT s.slot_id FROM slot_state st JOIN slots s USING(slot_id)
               WHERE st.sku=? AND st.occupied=1 ORDER BY s.aisle, s.bay, s.level""",
            (sku.upper(),)).fetchall()
        return {"sku": self.sku(row), "slots": [self.slot(r[0]) for r in slots]}

    def summary(self) -> dict:
        slots = self.all_slots()
        totals = self.counts(slots)
        zones = []
        for z in self.db.list_zones():
            zj = self.zone(z["zone_id"])
            zones.append({"zone_id": zj["zone_id"], "name": zj["name"], "counts": zj["counts"]})
        last = self.db.conn.execute("SELECT MAX(ts) FROM observations").fetchone()[0]
        if last is None:
            last = self.db.conn.execute("SELECT MAX(ts) FROM frames").fetchone()[0]
        since = (self.now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
        events_24h = self.db.conn.execute(
            "SELECT COUNT(*) FROM events WHERE ts>=?", (since,)).fetchone()[0]
        failures_24h = self.db.conn.execute(
            "SELECT COUNT(*) FROM events WHERE type='READ_FAILED' AND ts>=?", (since,)).fetchone()[0]
        per_aisle = []
        for aisle in sorted({s["aisle"] for s in slots}):
            group = [s for s in slots if s["aisle"] == aisle]
            per_aisle.append({
                "aisle": aisle, "slots": len(group),
                "occupied": sum(1 for s in group if s["state"]["status"] == "occupied"),
                "not_yet_observed": sum(1 for s in group if s["state"]["status"] == "unknown"),
            })
        return {
            "total_slots": totals["total"], "occupied": totals["occupied"],
            "empty": totals["empty"], "not_yet_observed": totals["unknown"],
            "occupied_with_damage": totals["damaged"],
            "observations_in_review_queue": len(self._open),
            "open_review_items": len(self._open),
            "wrong_location_slots": totals["wrong_location"],
            "stale_slots": totals["stale"],
            "events_last_24h": events_24h, "read_failures_24h": failures_24h,
            "last_frame_at": iso(last), "rollout_mode": self.settings.get("rollout_mode", "assisted"),
            "mock_mode": self.mock_mode, "per_aisle": per_aisle, "per_zone": zones,
        }

    # ---- jobs / chat -------------------------------------------------------------------
    def job(self, row: dict) -> dict:
        summary = row.get("summary") or {}
        return {
            "job_id": row["job_id"], "kind": row["kind"], "camera_id": row["camera_id"],
            "status": row["status"], "created_at": iso(row["created_at"]),
            "finished_at": iso(row["finished_at"]),
            "progress": summary.get("progress", {"done": 0, "total": 0}),
            "outcomes": summary.get("outcomes", []), "frame_id": summary.get("frame_id"),
        }

    def conversation(self, row: dict, message_count: int | None = None) -> dict:
        if message_count is None:
            message_count = self.db.conn.execute(
                "SELECT COUNT(*) FROM messages WHERE conv_id=?", (row["conv_id"],)).fetchone()[0]
        return {"conv_id": row["conv_id"], "title": row["title"],
                "created_at": iso(row["created_at"]), "updated_at": iso(row["updated_at"]),
                "message_count": message_count}

    def message(self, row: dict) -> dict:
        calls = []
        for c in self.db.conn.execute(
                "SELECT * FROM tool_calls WHERE msg_id=? ORDER BY created_at, call_id",
                (row["msg_id"],)):
            calls.append({
                "call_id": c["call_id"], "name": c["name"],
                "arguments": json.loads(c["arguments_json"] or "{}"),
                "level": c["level"], "status": c["status"], "duration_ms": c["duration_ms"],
                "result_preview": (c["result_json"] or "")[:500] if c["result_json"] else None,
            })
        return {
            "msg_id": row["msg_id"], "role": row["role"], "content": row["content"],
            "references": json.loads(row["references_json"] or "[]"),
            "tool_calls": calls,
            "usage": json.loads(row["usage_json"]) if row["usage_json"] else None,
            "created_at": iso(row["created_at"]),
        }

    def approval(self, row: dict) -> dict:
        args = json.loads(row["args_json"] or "{}")
        action = row["action"]
        if action == "request_fresh_reading":
            summary = f"Re-read slot {args.get('slot_id')} from its camera"
        elif action == "change_expected_sku":
            summary = f"Set expected SKU of {args.get('slot_id')} to {args.get('sku')}"
        else:
            summary = f"Run {action}"
        return {"approval_id": row["approval_id"], "action": action, "args": args,
                "level": row["level"], "summary": summary, "status": row["status"],
                "created_at": iso(row["created_at"])}

    # ---- time series -------------------------------------------------------------------
    def timeseries(self, metric: str, bucket: str = "1h", from_: str | None = None,
                   to: str | None = None, zone_id: str | None = None) -> dict:
        step = _BUCKETS.get(bucket, timedelta(hours=1))
        end = _parse(to) or self.now
        start = _parse(from_)
        if start is None:
            start = end - step * 24
        start = _floor(start, step)
        points = []
        t = start
        while t < end:
            nxt = t + step
            points.append({"t": iso(t), "value": self._metric_value(metric, t, nxt, zone_id)})
            t = nxt
        return {"metric": metric, "bucket": bucket if bucket in _BUCKETS else "1h",
                "unit": METRIC_UNITS.get(metric, ""), "points": points}

    def _zone_clause(self, zone_id: str | None) -> tuple[str, list]:
        if not zone_id:
            return "", []
        return (" AND slot_id IN (SELECT s.slot_id FROM slots s JOIN cameras c USING(camera_id) "
                "WHERE c.zone_id=?)", [zone_id])

    def _metric_value(self, metric: str, start: datetime, end: datetime,
                      zone_id: str | None) -> float:
        clause, args = self._zone_clause(zone_id)
        s, e = iso(start), iso(end)
        if metric == "occupied_slots":
            q = "SELECT COUNT(*) FROM slot_state WHERE occupied=1 AND updated_at<? "
            if zone_id:
                q += " AND slot_id IN (SELECT s.slot_id FROM slots s JOIN cameras c USING(camera_id) WHERE c.zone_id=?)"
            return float(self.db.conn.execute(q, (e, *args)).fetchone()[0])
        if metric == "events":
            return float(self.db.conn.execute(
                f"SELECT COUNT(*) FROM events WHERE ts>=? AND ts<?{clause}", (s, e, *args)).fetchone()[0])
        if metric == "review_items":
            return float(self.db.conn.execute(
                f"SELECT COUNT(*) FROM events WHERE type='NEEDS_REVIEW' AND ts>=? AND ts<?{clause}",
                (s, e, *args)).fetchone()[0])
        if metric == "read_failures":
            return float(self.db.conn.execute(
                f"SELECT COUNT(*) FROM events WHERE type='READ_FAILED' AND ts>=? AND ts<?{clause}",
                (s, e, *args)).fetchone()[0])
        if metric in {"read_latency_p50", "read_latency_p95"}:
            vals = [r[0] for r in self.db.conn.execute(
                f"SELECT latency_s FROM observations WHERE latency_s IS NOT NULL AND ts>=? AND ts<?{clause}",
                (s, e, *args))]
            if not vals:
                return 0.0
            vals.sort()
            pct = 0.5 if metric.endswith("p50") else 0.95
            idx = min(len(vals) - 1, max(0, int(round(pct * (len(vals) - 1)))))
            return round(float(vals[idx]), 3)
        if metric == "parse_retries":
            rows = self.db.conn.execute(
                f"SELECT attempts FROM observations WHERE attempts IS NOT NULL AND ts>=? AND ts<?{clause}",
                (s, e, *args))
            return float(sum(max(0, (r[0] or 1) - 1) for r in rows))
        return 0.0


def _floor(dt: datetime, step: timedelta) -> datetime:
    seconds = int(step.total_seconds())
    epoch = int(dt.timestamp())
    return datetime.fromtimestamp(epoch - epoch % seconds, tz=timezone.utc)
