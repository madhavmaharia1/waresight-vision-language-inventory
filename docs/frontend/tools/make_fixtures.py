#!/usr/bin/env python3
"""Build ../fixtures from the REAL backend code (tracker, db, schemas), so field names and edge cases are authentic.

  PYTHONPATH=/path/to/waresight_project python make_fixtures.py

What is real: slot state, observations, events and review items come out of waresight.tracker.SlotTracker fed with
scripted readings. What is fabricated: pictures (placeholders), timestamps, time series, eval numbers, chat text.
Everything fabricated is demo data for UI development only. It must never be shown as a measured result.
"""
import json, random, sqlite3, sys, textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw

from waresight.db import InventoryDB
from waresight.schemas import SceneReading
from waresight.tracker import SlotTracker

ROOT = Path(__file__).resolve().parent.parent
FX = ROOT / "fixtures"
IMG = FX / "images"
FX.mkdir(exist_ok=True); IMG.mkdir(exist_ok=True)
rng = random.Random(304)
NOW = datetime(2026, 11, 1, 14, 0, tzinfo=timezone.utc)          # "current time" of the fixture world
START = NOW - timedelta(hours=8)
STALE_AFTER_S = 1800
COMMIT = 2

SKUS = {"SKU-1001": "Bottled water 500ml x24", "SKU-2002": "Paper towels x12", "SKU-3003": "Canned tomatoes x48",
        "SKU-4004": "Laundry detergent 5L x4", "SKU-5005": "Printer paper A4, 5 reams", "SKU-6006": "Olive oil 1L x12",
        "SKU-7007": "Rice 10kg x20", "SKU-8008": "Dishwasher tablets x6"}
ZONES = {"zone-A": ("Aisle A", "Bays 1 to 3, two levels", "A", "cam-A1"),
         "zone-B": ("Aisle B", "Bays 1 to 3, two levels", "B", "cam-B1"),
         "zone-C": ("Aisle C", "Bays 1 to 3, two levels (camera offline for two slots)", "C", "cam-C1")}
EXPECTED = {"A": ["SKU-1001", "SKU-2002", "SKU-3003"], "B": ["SKU-4004", "SKU-5005", "SKU-6006"], "C": ["SKU-7007", "SKU-8008", "SKU-1001"]}

# ------------------------------------------------------------------ build a migrated database
clock_t = [START]
def clock(): return clock_t[0].isoformat(timespec="seconds")
db = InventoryDB(":memory:", clock=clock)
db.conn.executescript((ROOT / "migrations" / "001_frontend_support.sql").read_text())
for sku, name in SKUS.items(): db.upsert_sku(sku, name)
for zid, (name, desc, aisle, cam) in ZONES.items():
    db.conn.execute("INSERT INTO zones VALUES (?,?,?,?,?,?)", (zid, name, desc, 2, 3, START.isoformat()))
    db.add_camera(cam, aisle, f"Fixed camera facing aisle {aisle}")
    db.conn.execute("UPDATE cameras SET zone_id=? WHERE camera_id=?", (zid, cam))
    for row in range(2):
        for col in range(3):
            level, bay = 2 - row, col + 1                            # top row = level 2
            sid = f"{aisle}-{bay:02d}-{level}"
            db.add_slot(sid, cam, aisle, bay, level, roi=(col / 3, row / 2, (col + 1) / 3, (row + 1) / 2),
                        expected_sku=EXPECTED[aisle][col] if level == 1 else EXPECTED[aisle][(col + 1) % 3])
            db.conn.execute("UPDATE slots SET grid_row=?, grid_col=? WHERE slot_id=?", (row, col, sid))
db.conn.commit()
tracker = SlotTracker(db, commit_streak=COMMIT, min_confidence=0.5)
SLOTS = [r["slot_id"] for r in db.conn.execute("SELECT slot_id FROM slots ORDER BY slot_id")]
expected = {r["slot_id"]: r["expected_sku"] for r in db.conn.execute("SELECT slot_id, expected_sku FROM slots")}

def reading(sku=None, load="loaded", damage=(), conf=0.92, count=1, listed=None, label=True):
    n = count if listed is None else listed
    pallets = [{"load_state": load, "label_text": (f"{sku} LOT {rng.randint(2400, 2499)} QTY {rng.choice([24, 48, 12])}" if (sku and label) else None),
                "sku": sku, "stack_layers": rng.randint(2, 5) if load != "empty_pallet" else 0, "damage": list(damage),
                "legible": bool(sku and label), "confidence": conf} for _ in range(n)]
    return SceneReading.model_validate({"pallet_count": count, "pallets": pallets, "scene_confidence": min(conf + 0.03, 1.0), "notes": None})
EMPTY = lambda: SceneReading.model_validate({"pallet_count": 0, "pallets": [], "scene_confidence": 0.95, "notes": None})

obs_meta = {}                                                        # obs_id -> dict(image, latency...)
def ingest(slot_id, rd, minutes_ahead=10):
    clock_t[0] += timedelta(minutes=minutes_ahead)
    res = tracker.ingest(slot_id, rd, image_ref=None)
    lat = round(rng.uniform(2.1, 5.8), 2)
    db.conn.execute("UPDATE observations SET latency_s=?, attempts=1, model='gemma-4-12B-it', simulated=1 WHERE obs_id=?", (lat, res.obs_id))
    obs_meta[res.obs_id] = {"slot_id": slot_id, "reading": rd, "status": res.status}
    db.conn.commit()
    return res

# ------------------------------------------------------------------ scripted timeline
unobserved = {"C-03-2", "C-02-1"}                                    # never read (camera offline), shows "unknown"
for sid in SLOTS:
    if sid in unobserved: continue
    r = rng.random()
    if r < 0.18: ingest(sid, EMPTY(), 1)
    else:
        sku = expected[sid] if rng.random() < 0.9 else rng.choice(list(SKUS))
        ingest(sid, reading(sku), 1)
for _ in range(2): ingest("A-03-1", EMPTY(), 20)                                       # PALLET_REMOVED
for _ in range(2): ingest("A-03-1", reading("SKU-3003"), 25)                           # PALLET_PLACED + WRONG_LOCATION
for _ in range(2): ingest("B-02-2", reading(expected["B-02-2"], damage=["torn_wrap"]), 30)   # DAMAGE_FLAGGED
for _ in range(2): ingest("B-01-1", reading("SKU-6006"), 15)                           # SKU_CHANGED
for _ in range(2): ingest("A-02-2", reading(expected["A-02-2"], load="partial"), 22)   # LOAD_STATE_CHANGED
ingest("C-01-1", reading("SKU-7007", conf=0.31), 12)                                   # NEEDS_REVIEW low confidence
ingest("C-01-2", reading("SKU-9999"), 8)                                               # NEEDS_REVIEW unknown SKU
ingest("B-03-2", reading("SKU-6006", count=2, listed=1), 9)                            # NEEDS_REVIEW count mismatch
ingest("A-01-2", EMPTY(), 40)                                                          # pending change (streak 1 of 2)
clock_t[0] += timedelta(minutes=6)
db.add_event("C-02-2", "READ_FAILED", "warn", {"error": "empty content: a thinking model may have spent max_tokens on reasoning"}, None)
db.conn.commit()

# one review item already resolved (shows history and the REVIEW_RESOLVED event)
resolved_obs = db.conn.execute("SELECT obs_id FROM observations WHERE slot_id='C-01-1' AND status='review' ORDER BY obs_id LIMIT 1").fetchone()[0]
db.conn.execute("INSERT INTO review_resolutions VALUES (?,?,?,?,?,?)", (resolved_obs, "reject", None, "Label blurred, shelf looks empty on site", "reviewer1", clock()))
db.add_event("C-01-1", "REVIEW_RESOLVED", "info", {"obs_id": resolved_obs, "decision": "reject", "resolved_by": "reviewer1"}, resolved_obs)
db.conn.commit()
for i in range(3):                                                                     # one more review item so the queue has 3 open
    pass
clock_t[0] = NOW

# ------------------------------------------------------------------ placeholder pictures
def font(): 
    return None
def draw_crop(path, rd, status):
    im = Image.new("RGB", (320, 240), (168, 170, 172)); d = ImageDraw.Draw(im)
    for y in range(240): d.line([(0, y), (320, y)], fill=(150 + y // 12, 152 + y // 12, 154 + y // 12))
    p = rd.pallets[0] if rd.pallets else None
    if p:
        d.rectangle([30, 150, 290, 205], fill=(150, 104, 58), outline=(90, 60, 30), width=3)
        for x in range(60, 290, 55): d.line([(x, 150), (x, 205)], fill=(90, 60, 30), width=3)
        if p.load_state != "empty_pallet":
            top = 60 if p.load_state == "loaded" else 105
            d.rectangle([45, top, 275, 150], fill=(196, 170, 120), outline=(120, 100, 70), width=3)
            for x in range(105, 275, 60): d.line([(x, top), (x, 150)], fill=(150, 130, 95), width=2)
            if p.sku:
                d.rectangle([160, top + 15, 262, top + 55], fill=(250, 250, 250), outline=(0, 0, 0), width=2)
                d.text((166, top + 22), p.sku, fill=(0, 0, 0)); d.text((166, top + 38), "LOT 2417", fill=(60, 60, 60))
            if "torn_wrap" in p.damage:
                d.line([(55, top + 10), (140, 148)], fill=(240, 240, 255), width=5)
    d.text((6, 224), "FIXTURE IMAGE", fill=(255, 255, 255))
    im.save(path, quality=85)

for oid, m in obs_meta.items(): draw_crop(IMG / f"obs_{oid}.jpg", m["reading"], m["status"])
for zid, (_, _, aisle, cam) in ZONES.items():                                           # zone frames: latest crops tiled 3x2
    frame = Image.new("RGB", (960, 480), (40, 40, 40))
    for r in db.conn.execute("SELECT slot_id, grid_row, grid_col FROM slots WHERE camera_id=?", (cam,)):
        last = db.conn.execute("SELECT obs_id FROM observations WHERE slot_id=? ORDER BY obs_id DESC LIMIT 1", (r["slot_id"],)).fetchone()
        tile = Image.open(IMG / f"obs_{last[0]}.jpg").resize((320, 240)) if last else Image.new("RGB", (320, 240), (60, 60, 60))
        frame.paste(tile, (r["grid_col"] * 320, r["grid_row"] * 240))
    fd = ImageDraw.Draw(frame)
    for x in (320, 640): fd.line([(x, 0), (x, 480)], fill=(255, 255, 255), width=1)
    fd.line([(0, 240), (960, 240)], fill=(255, 255, 255), width=1); fd.text((8, 8), f"{cam} FIXTURE FRAME", fill=(255, 255, 255))
    frame.save(IMG / f"frame_{zid}.jpg", quality=82)

# ------------------------------------------------------------------ serializers (reference implementation for the backend agent)
iso = lambda s: s if s is None else datetime.fromisoformat(s).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def sku_name(s): return SKUS.get(s) if s else None
def open_review_ids():
    return {r["obs_id"] for r in db.conn.execute("SELECT o.obs_id FROM observations o LEFT JOIN review_resolutions r USING(obs_id) WHERE o.status='review' AND r.obs_id IS NULL")}
OPEN = open_review_ids()

def state_json(slot_id):
    st = db.get_state(slot_id)
    if not st:
        return {"status": "unknown", "load_state": None, "sku": None, "sku_name": None, "label_text": None, "damage": [], "updated_at": None,
                "pending": None, "pending_streak": 0, "commit_streak_required": COMMIT}
    pend = json.loads(st["pending_json"]) if st["pending_json"] else None
    return {"status": "occupied" if st["occupied"] else "empty", "load_state": st["load_state"], "sku": st["sku"], "sku_name": sku_name(st["sku"]),
            "label_text": st["label_text"], "damage": json.loads(st["damage_json"]), "updated_at": iso(st["updated_at"]),
            "pending": ({"occupied": bool(pend["occupied"]), "load_state": pend["load_state"], "sku": pend["sku"], "damage": pend["damage"]} if pend else None),
            "pending_streak": st["pending_streak"], "commit_streak_required": COMMIT}

def slot_json(slot_id):
    s = dict(db.conn.execute("SELECT s.*, c.zone_id FROM slots s JOIN cameras c USING(camera_id) WHERE slot_id=?", (slot_id,)).fetchone())
    st = state_json(slot_id)
    last = db.conn.execute("SELECT * FROM observations WHERE slot_id=? ORDER BY obs_id DESC LIMIT 1", (slot_id,)).fetchone()
    age = (NOW - datetime.fromisoformat(st["updated_at"].replace("Z", "+00:00"))).total_seconds() if st["updated_at"] else None
    flags = {"stale": bool(age is not None and age > STALE_AFTER_S), "damaged": st["status"] == "occupied" and bool(st["damage"]),
             "wrong_location": bool(st["status"] == "occupied" and st["sku"] and s["expected_sku"] and st["sku"] != s["expected_sku"]),
             "needs_review": any(o["obs_id"] in OPEN for o in db.conn.execute("SELECT obs_id FROM observations WHERE slot_id=?", (slot_id,)))}
    return {"slot_id": slot_id, "zone_id": s["zone_id"], "camera_id": s["camera_id"], "aisle": s["aisle"], "bay": s["bay"], "level": s["level"],
            "grid_row": s["grid_row"], "grid_col": s["grid_col"], "roi": {"x0": s["roi_x0"], "y0": s["roi_y0"], "x1": s["roi_x1"], "y1": s["roi_y1"]},
            "expected_sku": s["expected_sku"], "capacity": s["capacity"], "state": st, "flags": flags,
            "last_observation": ({"obs_id": last["obs_id"], "ts": iso(last["ts"]), "status": last["status"], "confidence": last["confidence"],
                                  "image_url": f"/api/v1/observations/{last['obs_id']}/image"} if last else None)}

def counts(slots):
    c = {"total": len(slots), "occupied": 0, "empty": 0, "unknown": 0, "damaged": 0, "needs_review": 0, "wrong_location": 0, "stale": 0}
    for s in slots:
        c[s["state"]["status"]] += 1
        for k in ("damaged", "needs_review", "wrong_location", "stale"): c[k] += int(s["flags"][k])
    return c

def zone_json(zid):
    name, desc, aisle, cam = ZONES[zid]
    slots = [slot_json(r[0]) for r in db.conn.execute("SELECT slot_id FROM slots JOIN cameras USING(camera_id) WHERE zone_id=? ORDER BY grid_row, grid_col", (zid,))]
    last = db.conn.execute("SELECT MAX(o.ts) FROM observations o JOIN slots s USING(slot_id) JOIN cameras c USING(camera_id) WHERE c.zone_id=?", (zid,)).fetchone()[0]
    return {"zone_id": zid, "name": name, "description": desc, "grid_rows": 2, "grid_cols": 3, "camera_ids": [cam], "counts": counts(slots),
            "last_frame_at": iso(last), "latest_frame_url": f"/api/v1/cameras/{cam}/frame"}, slots

def camera_json(cam):
    r = dict(db.conn.execute("SELECT * FROM cameras WHERE camera_id=?", (cam,)).fetchone())
    z, _ = zone_json(r["zone_id"])
    return {"camera_id": cam, "zone_id": r["zone_id"], "aisle": r["aisle"], "description": r["description"], "source_type": "upload", "source_url": None,
            "poll_interval_s": None, "latest_frame_url": f"/api/v1/cameras/{cam}/frame", "last_frame_at": z["last_frame_at"],
            "slot_count": db.conn.execute("SELECT COUNT(*) FROM slots WHERE camera_id=?", (cam,)).fetchone()[0], "rois_etag": f'"{cam}-v1"'}

def zone_of(slot_id): return db.conn.execute("SELECT c.zone_id FROM slots s JOIN cameras c USING(camera_id) WHERE slot_id=?", (slot_id,)).fetchone()[0]
def event_json(e):
    return {"event_id": e["event_id"], "ts": iso(e["ts"]), "slot_id": e["slot_id"], "zone_id": zone_of(e["slot_id"]), "type": e["type"], "severity": e["severity"],
            "detail": json.loads(e["detail_json"]), "obs_id": e["obs_id"], "simulated": True}
def obs_json(o):
    res = db.conn.execute("SELECT * FROM review_resolutions WHERE obs_id=?", (o["obs_id"],)).fetchone()
    return {"obs_id": o["obs_id"], "slot_id": o["slot_id"], "ts": iso(o["ts"]), "status": o["status"], "confidence": o["confidence"], "review_reason": o["review_reason"],
            "reading": json.loads(o["reading_json"]), "image_url": f"/api/v1/observations/{o['obs_id']}/image", "frame_id": None, "latency_s": o["latency_s"],
            "attempts": o["attempts"], "model": o["model"], "simulated": True, "job_id": None,
            "resolution": ({"obs_id": res["obs_id"], "decision": res["decision"], "edits": None, "note": res["note"], "resolved_by": res["resolved_by"],
                            "resolved_at": iso(res["resolved_at"])} if res else None)}
def review_json(o):
    return {"obs_id": o["obs_id"], "slot_id": o["slot_id"], "zone_id": zone_of(o["slot_id"]), "ts": iso(o["ts"]), "reason": o["review_reason"], "confidence": o["confidence"],
            "reading": json.loads(o["reading_json"]), "image_url": f"/api/v1/observations/{o['obs_id']}/image", "current_state": state_json(o["slot_id"]),
            "expected_sku": expected[o["slot_id"]], "simulated": True}

# ------------------------------------------------------------------ write files
def w(name, obj):
    (FX / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")

all_slots = [slot_json(s) for s in SLOTS]
zones, details = [], {}
for zid in ZONES:
    z, slots = zone_json(zid); zones.append(z)
    details[zid] = {"zone": z, "cameras": [camera_json(ZONES[zid][3])], "slots": slots}
w("zones.json", zones)
for zid, d in details.items(): w(f"zone_{zid}.json", d)
w("cameras.json", [camera_json(z[3]) for z in ZONES.values()])
w("slots_page1.json", {"items": all_slots[:12], "next_cursor": "c2xvdDoxMg"})
w("slots_page2.json", {"items": all_slots[12:], "next_cursor": None})
focus = "A-03-1"
w(f"slot_{focus}.json", slot_json(focus))
obs_rows = db.conn.execute("SELECT * FROM observations WHERE slot_id=? ORDER BY obs_id DESC", (focus,)).fetchall()
w(f"slot_{focus}_observations.json", {"items": [obs_json(o) for o in obs_rows], "next_cursor": None})
w(f"slot_{focus}_events.json", {"items": [event_json(e) for e in db.conn.execute("SELECT * FROM events WHERE slot_id=? ORDER BY event_id DESC", (focus,))], "next_cursor": None})
ev_all = [event_json(e) for e in db.conn.execute("SELECT * FROM events ORDER BY event_id DESC")]
w("events_page1.json", {"items": ev_all[:20], "next_cursor": "ZXZlbnQ6MjA"})
w("events_page2.json", {"items": ev_all[20:40], "next_cursor": None})
w("event_detail.json", next(e for e in ev_all if e["type"] == "WRONG_LOCATION"))
rq = [review_json(o) for o in db.conn.execute("SELECT * FROM observations WHERE status='review' ORDER BY obs_id DESC") if o["obs_id"] in OPEN]
w("review.json", {"items": rq, "next_cursor": None})
w("observation_detail.json", obs_json(obs_rows[0]))
on_hand = {s: [x for x in all_slots if x["state"]["sku"] == s and x["state"]["status"] == "occupied"] for s in SKUS}
skus = [{"sku": s, "name": n, "pallets_on_hand": len(on_hand[s]), "locations": len(on_hand[s])} for s, n in SKUS.items()]
w("skus.json", {"items": skus, "next_cursor": None})
w("sku_locations_SKU-1001.json", {"sku": next(x for x in skus if x["sku"] == "SKU-1001"), "slots": on_hand["SKU-1001"]})

# summary
zc = [{"zone_id": z["zone_id"], "name": z["name"], "counts": z["counts"]} for z in zones]
tot = counts(all_slots)
last_ts = db.conn.execute("SELECT MAX(ts) FROM observations").fetchone()[0]
w("summary.json", {"total_slots": tot["total"], "occupied": tot["occupied"], "empty": tot["empty"], "not_yet_observed": tot["unknown"],
                   "occupied_with_damage": tot["damaged"], "observations_in_review_queue": len(OPEN), "open_review_items": len(OPEN),
                   "wrong_location_slots": tot["wrong_location"], "stale_slots": tot["stale"],
                   "events_last_24h": len(ev_all), "read_failures_24h": sum(1 for e in ev_all if e["type"] == "READ_FAILED"),
                   "last_frame_at": iso(last_ts), "rollout_mode": "assisted", "mock_mode": True,
                   "per_aisle": [{"aisle": a, "slots": sum(1 for s in all_slots if s["aisle"] == a),
                                  "occupied": sum(1 for s in all_slots if s["aisle"] == a and s["state"]["status"] == "occupied"),
                                  "not_yet_observed": sum(1 for s in all_slots if s["aisle"] == a and s["state"]["status"] == "unknown")} for a in "ABC"],
                   "per_zone": zc})

# time series (fabricated)
def series(metric, unit, base, amp, bucket="1h", n=24, integer=False):
    pts = []
    for i in range(n):
        t = NOW - timedelta(hours=n - 1 - i)
        v = max(0, base + amp * __import__("math").sin(i / 3.2) + rng.uniform(-amp / 3, amp / 3))
        pts.append({"t": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "value": float(round(v)) if integer else round(v, 2)})
    return {"metric": metric, "bucket": bucket, "unit": unit, "points": pts}
w("timeseries_occupied_slots.json", series("occupied_slots", "slots", 12, 2, integer=True))
w("timeseries_events.json", series("events", "events", 3, 3, integer=True))
w("timeseries_read_latency_p50.json", series("read_latency_p50", "s", 3.4, 0.6))
w("timeseries_review_items.json", series("review_items", "items", 1, 1.5, integer=True))

# meta, system
w("meta.json", {"version": "1.0.0-fixture", "mock_mode": True, "rollout_mode": "assisted", "auth_mode": "local", "timezone": "Asia/Dubai",
                "features": {"chat": True, "alerts": True, "audit": True, "annotation": True, "evaluation": True, "demo": True, "calibration": True, "approvals": True},
                "limits": {"max_upload_mb": 15, "chat_max_chars": 4000}})
w("health.json", {"status": "ok", "version": "1.0.0-fixture", "db_ok": True, "mock_mode": True})
w("models_status.json", [
    {"role": "vision", "base_url": "http://localhost:8001/v1", "model": "gemma-4-12B-it", "status": "up", "latency_ms": 41, "served_models": ["gemma-4-12B-it"],
     "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}, "max_tokens": 1200, "thinking": "off", "last_checked_at": iso(NOW.isoformat()), "error": None},
    {"role": "agent", "base_url": "http://localhost:8002/v1", "model": "qwen3.8-27b", "status": "down", "latency_ms": None, "served_models": [],
     "extra_body": {"chat_template_kwargs": {"enable_thinking": False}}, "max_tokens": 1500, "thinking": "off", "last_checked_at": iso(NOW.isoformat()),
     "error": "APIConnectionError: Connection error."}])
w("settings.json", {"rollout_mode": "assisted", "commit_streak": 2, "min_confidence": 0.5, "parallel_reads": 2, "max_image_side": 1280, "temperature": 0.0,
                    "stale_after_s": STALE_AFTER_S, "frame_retention_days": 14, "timezone": "Asia/Dubai", "slack_webhook_configured": False})
w("me_admin.json", {"user_id": "u-1", "username": "talha", "role": "admin", "csrf_token": "fixture-csrf-token", "auth_mode": "local"})
w("users.json", [{"user_id": "u-1", "username": "talha", "role": "admin", "disabled": False, "created_at": "2026-10-20T08:00:00Z"},
                 {"user_id": "u-2", "username": "reviewer1", "role": "reviewer", "disabled": False, "created_at": "2026-10-21T08:00:00Z"},
                 {"user_id": "u-3", "username": "viewer1", "role": "viewer", "disabled": False, "created_at": "2026-10-21T08:05:00Z"}])
w("problem_example.json", {"type": "https://waresight.local/problems/slot-not-found", "title": "Slot not found", "status": 404,
                           "detail": "No slot with id Z-99-9", "code": "slot_not_found"})

# jobs
outs = [{"slot_id": s, "read_ok": True, "latency_s": round(rng.uniform(2, 5), 2), "status": rng.choice(["unchanged", "unchanged", "pending", "committed"]),
         "events": [], "obs_id": None, "error": None} for s in ["A-01-2", "A-02-2", "A-03-2", "A-01-1", "A-02-1", "A-03-1"]]
outs[2].update({"read_ok": False, "status": None, "error": "APIConnectionError: Connection error."})
w("job_running.json", {"job_id": "job-0007", "kind": "ingest_frame", "camera_id": "cam-A1", "status": "running", "created_at": iso(NOW.isoformat()),
                       "finished_at": None, "progress": {"done": 4, "total": 6}, "outcomes": outs[:4], "frame_id": 41})
w("job_done.json", {"job_id": "job-0006", "kind": "ingest_frame", "camera_id": "cam-A1", "status": "done", "created_at": iso((NOW - timedelta(minutes=9)).isoformat()),
                    "finished_at": iso((NOW - timedelta(minutes=9) + timedelta(seconds=19)).isoformat()), "progress": {"done": 6, "total": 6}, "outcomes": outs, "frame_id": 40})

# chat
refs = [{"type": "sku", "id": "SKU-1001", "label": "Bottled water 500ml x24"}] + [{"type": "slot", "id": s["slot_id"]} for s in on_hand["SKU-1001"]]
loc_text = ", ".join(s["slot_id"] for s in on_hand["SKU-1001"])
user_q = "Where is SKU-1001 right now?"
answer = f"SKU-1001 (Bottled water 500ml x24) is currently in {len(on_hand['SKU-1001'])} slots: {loc_text}. Readings are from the latest committed state."
w("chat_conversations.json", {"items": [
    {"conv_id": "conv-1", "title": "Where is SKU-1001?", "created_at": "2026-11-01T13:50:00Z", "updated_at": "2026-11-01T13:52:10Z", "message_count": 2},
    {"conv_id": "conv-2", "title": "Damaged pallets this morning", "created_at": "2026-11-01T09:10:00Z", "updated_at": "2026-11-01T09:12:30Z", "message_count": 4}], "next_cursor": None})
w("chat_conversation_1.json", {"conversation": {"conv_id": "conv-1", "title": "Where is SKU-1001?", "created_at": "2026-11-01T13:50:00Z", "updated_at": "2026-11-01T13:52:10Z", "message_count": 2},
    "messages": [
        {"msg_id": 1, "role": "user", "content": user_q, "references": [], "tool_calls": [], "usage": None, "created_at": "2026-11-01T13:50:00Z"},
        {"msg_id": 2, "role": "assistant", "content": answer, "references": refs,
         "tool_calls": [{"call_id": "call_1", "name": "find_sku", "arguments": {"sku": "SKU-1001"}, "level": "L0", "status": "ok", "duration_ms": 12,
                         "result_preview": f"{len(on_hand['SKU-1001'])} slots"}],
         "usage": {"prompt_tokens": 912, "completion_tokens": 58}, "created_at": "2026-11-01T13:50:04Z"}]})
w("chat_suggestions.json", ["How many slots are occupied in Aisle A?", "Which pallets look damaged?", "What is in the review queue?",
                            "Show recent wrong-location events", "Where is SKU-2002?"])
sse = []
def ev(name, data, id_=None):
    sse.append((f"id: {id_}\n" if id_ else "") + f"event: {name}\ndata: {json.dumps(data)}\n")
ev("message.start", {"conversation_id": "conv-1", "message_id": 2, "model": "qwen3.8-27b"}, 1)
ev("tool.call", {"call_id": "call_1", "name": "find_sku", "arguments": {"sku": "SKU-1001"}, "level": "L0", "requires_approval": False}, 2)
ev("tool.result", {"call_id": "call_1", "name": "find_sku", "ok": True, "duration_ms": 12, "result_preview": f"{len(on_hand['SKU-1001'])} slots: {loc_text}",
                   "references": refs}, 3)
for i, chunk in enumerate(textwrap.wrap(answer, 28)): ev("token", {"delta": chunk + " "}, 4 + i)
ev("message.end", {"message_id": 2, "finish_reason": "stop", "usage": {"prompt_tokens": 912, "completion_tokens": 58}, "references": refs}, 99)
(FX / "chat_stream_example.sse").write_text("\n".join(sse) + "\n")
sse = []
ev("message.start", {"conversation_id": "conv-3", "message_id": 6, "model": "qwen3.8-27b"}, 1)
ev("tool.call", {"call_id": "call_9", "name": "request_fresh_reading", "arguments": {"slot_id": "A-03-1"}, "level": "L1", "requires_approval": True}, 2)
ev("approval.request", {"approval_id": "appr-1", "action": "request_fresh_reading", "args": {"slot_id": "A-03-1"}, "level": "L1",
                        "summary": "Re-read slot A-03-1 from the latest stored frame of cam-A1"}, 3)
ev("token", {"delta": "I asked for a fresh reading of A-03-1. Approve it to continue."}, 4)
ev("message.end", {"message_id": 6, "finish_reason": "awaiting_approval", "usage": {"prompt_tokens": 840, "completion_tokens": 33}, "references": [{"type": "slot", "id": "A-03-1"}]}, 5)
(FX / "chat_stream_with_approval.sse").write_text("\n".join(sse) + "\n")
sse = []
ev("error", {"code": "model_unavailable", "message": "The agent model server is not reachable."}, 1)
(FX / "chat_stream_error.sse").write_text("\n".join(sse) + "\n")

# global live stream example
sse = []
ev("slot.updated", {"slot": slot_json("A-03-1")}, 101)
ev("event.created", {"event": event_json(db.conn.execute("SELECT * FROM events WHERE type='WRONG_LOCATION' LIMIT 1").fetchone())}, 102)
ev("review.created", {"item": rq[0]}, 103)
ev("review.resolved", {"obs_id": resolved_obs, "decision": "reject", "resolved_by": "reviewer1"}, 104)
ev("job.progress", {"job_id": "job-0007", "done": 5, "total": 6, "outcome": outs[4]}, 105)
ev("job.completed", {"job": json.loads((FX / "job_done.json").read_text())}, 106)
ev("health.changed", {"role": "agent", "status": "down", "error": "APIConnectionError: Connection error."}, 107)
ev("notification.created", {"notification": {"notif_id": 5, "event_id": 3, "title": "Wrong location: A-03-1", "body": "SKU-3003 found, SKU-2002 expected",
                                                "severity": "warn", "created_at": "2026-11-01T13:40:00Z", "read_at": None, "link": "/slots/A-03-1"}}, 108)
ev("config.changed", {"keys": ["rollout_mode"], "settings": json.loads((FX / "settings.json").read_text())}, 109)
(FX / "stream_example.sse").write_text("\n".join(sse) + "\n")

# alerts
w("alert_rules.json", [
    {"rule_id": "rule-1", "name": "Wrong location or damage", "enabled": True,
     "match": {"event_types": ["WRONG_LOCATION", "DAMAGE_FLAGGED"], "severities": ["warn", "critical"], "zone_ids": [], "skus": []},
     "channels": ["in_app", "slack"], "cooldown_s": 600},
    {"rule_id": "rule-2", "name": "Read failures", "enabled": False,
     "match": {"event_types": ["READ_FAILED"], "severities": [], "zone_ids": [], "skus": []}, "channels": ["in_app"], "cooldown_s": 300}])
w("notifications.json", {"items": [
    {"notif_id": 5, "event_id": 3, "title": "Wrong location: A-03-1", "body": "SKU-3003 found, SKU-2002 expected", "severity": "warn",
     "created_at": "2026-11-01T13:40:00Z", "read_at": None, "link": "/slots/A-03-1"},
    {"notif_id": 4, "event_id": 6, "title": "Damage flagged: B-02-2", "body": "torn_wrap", "severity": "warn",
     "created_at": "2026-11-01T12:20:00Z", "read_at": "2026-11-01T12:30:00Z", "link": "/slots/B-02-2"}], "next_cursor": None})
w("alert_deliveries.json", {"items": [
    {"delivery_id": 9, "rule_id": "rule-1", "event_id": 3, "channel": "in_app", "status": "sent", "detail": None, "ts": "2026-11-01T13:40:01Z"},
    {"delivery_id": 8, "rule_id": "rule-1", "event_id": 3, "channel": "slack", "status": "suppressed_shadow", "detail": "rollout_mode=shadow at the time", "ts": "2026-11-01T13:40:01Z"},
    {"delivery_id": 7, "rule_id": "rule-1", "event_id": 6, "channel": "slack", "status": "failed", "detail": "HTTP 404 from webhook", "ts": "2026-11-01T12:20:02Z"}], "next_cursor": None})

# audit / KPIs
ent = lambda s, truth, match: {"slot_id": s["slot_id"], "ledger": {"occupied": s["state"]["status"] == "occupied", "load_state": s["state"]["load_state"], "sku": s["state"]["sku"],
                                                                  "label_text": s["state"]["label_text"], "damage": s["state"]["damage"]},
                               "truth": truth, "match": match, "checked_by": "talha" if truth else None, "checked_at": "2026-11-01T11:00:00Z" if truth else None}
sample = all_slots[:6]
entries = [ent(sample[0], {"occupied": True, "load_state": sample[0]["state"]["load_state"], "sku": sample[0]["state"]["sku"], "label_text": None, "damage": []}, True),
           ent(sample[1], {"occupied": False, "load_state": None, "sku": None, "label_text": None, "damage": []}, sample[1]["state"]["status"] == "empty"),
           *[ent(s, None, None) for s in sample[2:]]]
w("audits.json", {"items": [{"audit_id": "aud-1", "name": "Friday morning spot check", "created_at": "2026-11-01T10:30:00Z", "sample_size": 6, "status": "open", "checked": 2,
                             "matches": sum(1 for e in entries if e["match"])}], "next_cursor": None})
w("audit_detail.json", {"audit_id": "aud-1", "name": "Friday morning spot check", "created_at": "2026-11-01T10:30:00Z", "sample_size": 6, "status": "open",
                        "checked": 2, "matches": sum(1 for e in entries if e["match"]), "entries": entries})
w("kpis.json", {"ledger_accuracy": {"current": 0.92, "audits": 3, "series": [{"t": "2026-10-28T10:00:00Z", "value": 0.83, "audit_id": "aud-a"},
                                                                          {"t": "2026-10-30T10:00:00Z", "value": 0.88, "audit_id": "aud-b"},
                                                                          {"t": "2026-11-01T10:00:00Z", "value": 0.92, "audit_id": "aud-c"}]},
                "time_to_locate": {"chat_median_s": 14.0, "manual_median_s": 190.0, "n_chat": 8, "n_manual": 5},
                "review_queue_rate": {"value": 0.07, "window_days": 7}, "alert_rejection_rate": {"value": 0.12, "note": "alerts marked 'not useful' by staff"},
                "mis_slotted_found": 4, "damage_flagged": 3,
                "baseline_note": "FIXTURE VALUES. Real baselines come from the pilot (report Section 3.7)."})

# evaluation (numbers are fabricated; shapes come from the real scorer)
sys.path.insert(0, str(ROOT.parent.parent)) if False else None
from eval import eval_crops as E
def fake_run(name, acc, seed):
    r = random.Random(seed); res = []
    for i in range(400):
        gt = r.choices([0, 1, 2, 3, 4, 5, 6], [33, 23, 17, 13, 7, 4, 3])[0]
        kind = "background" if (gt == 0 and r.random() < .33) else ("confuser" if gt == 0 else "positive")
        pred = gt if r.random() < acc else max(0, gt + r.choice([-2, -1, 1, 1, 2]))
        if r.random() < 0.01: pred = None
        res.append({"id": f"val_{i:05d}", "gt": gt, "kind": kind, "subset": "subset-1", "raw": json.dumps({"pallet_count": pred}) if pred is not None else "I think there are some",
                    "pred": pred, "latency_s": round(r.uniform(1.8, 2.6), 3), "error": None})
    s = E.score(res); s["exact_match_ci95"] = list(E.bootstrap_ci([1 if x["pred"] == x["gt"] else 0 for x in res]))
    return {"name": name, "model": "gemma-4-12B-it", "split": "val", "extra_body": {}, "summary": s, "results": res}
base, tuned = fake_run("base_val", 0.41, 1), fake_run("tuned_val", 0.62, 2)
w("eval_runs.json", [{"name": r["name"], "model": r["model"], "split": r["split"], "n": r["summary"]["n"], "exact_match": r["summary"]["exact_match"],
                      "mae": r["summary"]["mae"], "created_at": "2026-11-01T12:00:00Z", "synthetic_fixture": True} for r in (base, tuned)])
w("eval_run_tuned_val.json", {k: tuned[k] for k in ("name", "model", "split", "extra_body", "summary")})
w("eval_compare.json", E.compare(base, tuned))
fails = [x for x in tuned["results"] if x["pred"] != x["gt"]][:12]
w("eval_failures.json", [{"id": f["id"], "gt": f["gt"], "pred": f["pred"], "kind": f["kind"], "raw": f["raw"], "image_url": f"/api/v1/datasets/data_out/images/val/{f['id']}.jpg"} for f in fails])
w("datasets.json", [{"name": "data_out", "built_at": "2026-11-01T09:00:00Z", "recipe_sha256": "ab12cd34ef56" + "0" * 52,
                     "card_markdown": "# LOCO pallet-counting set: data card\n\n- Split by capture environment (train 2,3,5 / val 1 / test 4).\n- Fixture text.",
                     "splits": [{"split": "train", "crops": 3000, "positive": 2010, "confuser": 660, "background": 330},
                                {"split": "val", "crops": 400, "positive": 268, "confuser": 88, "background": 44}],
                     "qa_sheet_urls": ["/api/v1/datasets/data_out/images/qa/train_contact_sheet.jpg"]}])

# annotation
w("annotation_sets.json", [{"set_id": "set-1", "name": "Label reading eval set v1", "created_at": "2026-11-01T09:30:00Z", "items": 24, "annotated": 7}])
w("annotation_items.json", {"items": [
    {"item_id": "it-1", "set_id": "set-1", "image_url": "/api/v1/annotation/items/it-1/image", "pallet_count": 1,
     "pallets": [{"load_state": "loaded", "label_text": "SKU-1001 LOT 2417 QTY 24", "sku": "SKU-1001", "damage": [], "legible": True}], "notes": None, "annotator": "talha", "updated_at": "2026-11-01T10:00:00Z"},
    {"item_id": "it-2", "set_id": "set-1", "image_url": "/api/v1/annotation/items/it-2/image", "pallet_count": None, "pallets": [], "notes": None, "annotator": None, "updated_at": "2026-11-01T09:31:00Z"}],
    "next_cursor": None})
w("demo_scenarios.json", [
    {"scenario_id": "morning-shift", "title": "Morning shift", "description": "Baseline, a pallet placed in the wrong slot, damage, then a removal.",
     "steps": ["Baseline reading of Aisle A", "Place SKU-3003 in A-03-1 (expected SKU-2002)", "Flag torn wrap on B-02-2", "Remove pallet from A-01-2"], "simulated": True},
    {"scenario_id": "noisy-camera", "title": "Noisy camera", "description": "Low-confidence and unreadable frames go to the review queue.",
     "steps": ["Blurred label", "Unknown SKU", "Count mismatch"], "simulated": True}])
w("audit_log.json", {"items": [{"id": 3, "ts": "2026-11-01T13:55:00Z", "actor": "talha", "action": "settings.update", "target": "rollout_mode",
                                "detail": {"from": "shadow", "to": "assisted"}}], "next_cursor": None})

(FX / "images" / ".gitkeep").write_text("")
print("fixtures:", len(list(FX.glob("*.json"))), "json,", len(list(FX.glob("*.sse"))), "sse,", len(list(IMG.glob("*.jpg"))), "images")
print("review open:", len(OPEN), "| events:", len(ev_all), "| wrong_location slots:", tot["wrong_location"], "| unknown slots:", tot["unknown"])
