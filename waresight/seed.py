"""Seed a realistic demo database and placeholder media.

The scripted timeline mirrors ``docs/frontend/tools/make_fixtures.py``: it goes through the real
``SlotTracker`` so debounce, review gating and event diffs are authentic.  Pictures are obvious
placeholders and every observation is flagged ``simulated``.
"""
from __future__ import annotations

import io
import json
import os
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw

from .db import InventoryDB
from .schemas import SceneReading
from .tracker import SlotTracker

SKUS = {"SKU-1001": "Bottled water 500ml x24", "SKU-2002": "Paper towels x12",
        "SKU-3003": "Canned tomatoes x48", "SKU-4004": "Laundry detergent 5L x4",
        "SKU-5005": "Printer paper A4, 5 reams", "SKU-6006": "Olive oil 1L x12",
        "SKU-7007": "Rice 10kg x20", "SKU-8008": "Dishwasher tablets x6"}
ZONES = {"zone-A": ("Aisle A", "Bays 1 to 3, two levels", "A", "cam-A1"),
         "zone-B": ("Aisle B", "Bays 1 to 3, two levels", "B", "cam-B1"),
         "zone-C": ("Aisle C", "Bays 1 to 3, two levels (camera offline for two slots)", "C", "cam-C1")}
EXPECTED = {"A": ["SKU-1001", "SKU-2002", "SKU-3003"],
            "B": ["SKU-4004", "SKU-5005", "SKU-6006"],
            "C": ["SKU-7007", "SKU-8008", "SKU-1001"]}
COMMIT_STREAK = 2
MODEL = "gemma-4-12B-it"


def _reading(sku=None, load="loaded", damage=(), conf=0.92, count=1, listed=None,
             label=True, rng=None) -> SceneReading:
    rng = rng or random.Random(0)
    n = count if listed is None else listed
    pallets = [{
        "load_state": load,
        "label_text": (f"{sku} LOT {rng.randint(2400, 2499)} QTY {rng.choice([24, 48, 12])}"
                       if (sku and label) else None),
        "sku": sku, "stack_layers": rng.randint(2, 5) if load != "empty_pallet" else 0,
        "damage": list(damage), "legible": bool(sku and label), "confidence": conf,
    } for _ in range(n)]
    return SceneReading.model_validate({"pallet_count": count, "pallets": pallets,
                                        "scene_confidence": min(conf + 0.03, 1.0), "notes": None})


def _empty() -> SceneReading:
    return SceneReading.model_validate({"pallet_count": 0, "pallets": [],
                                        "scene_confidence": 0.95, "notes": None})


def seed_if_empty(db: InventoryDB, settings, media, now: datetime | None = None) -> bool:
    if db.conn.execute("SELECT COUNT(*) FROM zones").fetchone()[0]:
        return False
    seed_database(db, settings, media, now)
    return True


def seed_database(db: InventoryDB, settings, media, now: datetime | None = None) -> None:
    now = now or datetime.now(timezone.utc)
    start = now - timedelta(hours=8)
    rng = random.Random(304)
    old_clock = db.clock
    clock_t = [start]
    db.clock = lambda: clock_t[0].isoformat(timespec="seconds")
    try:
        _seed_master(db, start)
        _seed_history(db, rng, now)
        _seed_identity_and_settings(db, settings, start)
        clock_t[0] = now
        _seed_media(db, media, now)
        _seed_annotation(db, start)
        _seed_chat(db, start, now)
        _seed_alerts(db, start)
        db.commit()
    finally:
        db.clock = old_clock


def _seed_master(db: InventoryDB, start: datetime) -> None:
    for sku, name in SKUS.items():
        db.upsert_sku(sku, name)
    for zid, (name, desc, aisle, cam) in ZONES.items():
        db.conn.execute(
            "INSERT INTO zones(zone_id,name,description,grid_rows,grid_cols,created_at) VALUES (?,?,?,?,?,?)",
            (zid, name, desc, 2, 3, start.isoformat(timespec="seconds")))
        db.add_camera(cam, aisle, f"Fixed camera facing aisle {aisle}")
        db.conn.execute("UPDATE cameras SET zone_id=?, source_type='upload' WHERE camera_id=?", (zid, cam))
        for row in range(2):
            for col in range(3):
                level, bay = 2 - row, col + 1
                sid = f"{aisle}-{bay:02d}-{level}"
                expected = EXPECTED[aisle][col] if level == 1 else EXPECTED[aisle][(col + 1) % 3]
                db.add_slot(sid, cam, aisle, bay, level,
                            roi=(col / 3, row / 2, (col + 1) / 3, (row + 1) / 2),
                            expected_sku=expected)
                db.conn.execute("UPDATE slots SET grid_row=?, grid_col=? WHERE slot_id=?",
                                (row, col, sid))
    db.commit()


def _seed_history(db: InventoryDB, rng: random.Random, now: datetime) -> None:
    tracker = SlotTracker(db, commit_streak=COMMIT_STREAK, min_confidence=0.5)
    slots = [r[0] for r in db.conn.execute("SELECT slot_id FROM slots ORDER BY slot_id")]
    expected = {r[0]: r[1] for r in db.conn.execute("SELECT slot_id, expected_sku FROM slots")}
    readings: dict[int, SceneReading] = {}
    clock = db.clock

    def bump(minutes: int):
        current = datetime.fromisoformat(clock())
        db.clock = lambda: (current + timedelta(minutes=minutes)).isoformat(timespec="seconds")

    # advance the mutable clock used by the tracker
    base = [datetime.fromisoformat(clock())]

    def tick(minutes: int):
        base[0] += timedelta(minutes=minutes)
        db.clock = lambda: base[0].isoformat(timespec="seconds")

    def ingest(slot_id: str, reading: SceneReading, minutes: int = 1):
        tick(minutes)
        res = tracker.ingest(slot_id, reading, image_ref=None)
        latency = round(rng.uniform(2.1, 5.8), 2)
        db.conn.execute(
            "UPDATE observations SET latency_s=?, attempts=1, model=?, simulated=1 WHERE obs_id=?",
            (latency, MODEL, res.obs_id))
        readings[res.obs_id] = reading
        db.commit()
        return res

    unobserved = {"C-03-2", "C-02-1"}
    for sid in slots:
        if sid in unobserved:
            continue
        if rng.random() < 0.18:
            ingest(sid, _empty(), 1)
        else:
            sku = expected[sid] if rng.random() < 0.9 else rng.choice(list(SKUS))
            ingest(sid, _reading(sku, rng=rng), 1)
    for _ in range(2):
        ingest("A-03-1", _empty(), 20)
    for _ in range(2):
        ingest("A-03-1", _reading("SKU-3003", rng=rng), 25)
    for _ in range(2):
        ingest("B-02-2", _reading(expected["B-02-2"], damage=["torn_wrap"], rng=rng), 30)
    for _ in range(2):
        ingest("B-01-1", _reading("SKU-6006", rng=rng), 15)
    for _ in range(2):
        ingest("A-02-2", _reading(expected["A-02-2"], load="partial", rng=rng), 22)
    ingest("C-01-1", _reading("SKU-7007", conf=0.31, rng=rng), 12)
    ingest("C-01-2", _reading("SKU-9999", rng=rng), 8)
    ingest("B-03-2", _reading("SKU-6006", count=2, listed=1, rng=rng), 9)
    ingest("A-01-2", _empty(), 40)
    tick(6)
    db.add_event("C-02-2", "READ_FAILED", "warn",
                 {"error": "empty content: a thinking model may have spent max_tokens on reasoning"})
    db.commit()

    row = db.conn.execute(
        "SELECT obs_id FROM observations WHERE slot_id='C-01-1' AND status='review' ORDER BY obs_id LIMIT 1"
    ).fetchone()
    if row:
        obs_id = row[0]
        db.conn.execute(
            "INSERT INTO review_resolutions(obs_id,decision,edits_json,note,resolved_by,resolved_at) "
            "VALUES (?,?,?,?,?,?)",
            (obs_id, "reject", None, "Label blurred, shelf looks empty on site",
             "reviewer1", db.clock()))
        db.add_event("C-01-1", "REVIEW_RESOLVED", "info",
                     {"obs_id": obs_id, "decision": "reject", "resolved_by": "reviewer1"}, obs_id)
        db.commit()

    # keep readings for the placeholder renderer
    db._seed_readings = readings  # type: ignore[attr-defined]
    db.clock = lambda: now.isoformat(timespec="seconds")


def _seed_identity_and_settings(db: InventoryDB, settings, start: datetime) -> None:
    from .api.auth import hash_password
    password = os.environ.get("WARESIGHT_DEFAULT_PASSWORD", "waresight")
    users = [("u-1", "talha", "admin"), ("u-2", "reviewer1", "reviewer"),
             ("u-3", "viewer1", "viewer")]
    for user_id, username, role in users:
        if not db.get_user_by_username(username):
            db.add_user(user_id, username, hash_password(password), role)
    defaults = {
        "rollout_mode": os.environ.get("WARESIGHT_ROLLOUT", "assisted"),
        "commit_streak": settings.commit_streak,
        "min_confidence": settings.min_confidence,
        "parallel_reads": settings.parallel_reads,
        "max_image_side": settings.max_image_side,
        "temperature": settings.vision.temperature,
        "stale_after_s": 1800,
        "frame_retention_days": 14,
        "timezone": "Asia/Dubai",
    }
    for key, value in defaults.items():
        if db.get_setting(key) is None:
            db.set_setting(key, value, "seed")
    db.commit()


def _draw_crop(reading: SceneReading, status: str) -> bytes:
    im = Image.new("RGB", (320, 240), (168, 170, 172))
    d = ImageDraw.Draw(im)
    for y in range(240):
        d.line([(0, y), (320, y)], fill=(150 + y // 12, 152 + y // 12, 154 + y // 12))
    p = reading.pallets[0] if reading.pallets else None
    if p:
        d.rectangle([30, 150, 290, 205], fill=(150, 104, 58), outline=(90, 60, 30), width=3)
        for x in range(60, 290, 55):
            d.line([(x, 150), (x, 205)], fill=(90, 60, 30), width=3)
        if p.load_state != "empty_pallet":
            top = 60 if p.load_state == "loaded" else 105
            d.rectangle([45, top, 275, 150], fill=(196, 170, 120), outline=(120, 100, 70), width=3)
            for x in range(105, 275, 60):
                d.line([(x, top), (x, 150)], fill=(150, 130, 95), width=2)
            if p.sku:
                d.rectangle([160, top + 15, 262, top + 55], fill=(250, 250, 250), outline=(0, 0, 0), width=2)
                d.text((166, top + 22), p.sku, fill=(0, 0, 0))
                d.text((166, top + 38), "LOT 2417", fill=(60, 60, 60))
            if "torn_wrap" in p.damage:
                d.line([(55, top + 10), (140, 148)], fill=(240, 240, 255), width=5)
    d.text((6, 224), "SIMULATED PLACEHOLDER", fill=(255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _seed_media(db: InventoryDB, media, now: datetime) -> None:
    readings: dict[int, SceneReading] = getattr(db, "_seed_readings", {})
    crops_dir = media.root / "crops"
    crops_dir.mkdir(parents=True, exist_ok=True)
    for obs_id, reading in readings.items():
        data = _draw_crop(reading, "review")
        (crops_dir / f"obs_{obs_id}.jpg").write_bytes(data)
        db.conn.execute("UPDATE observations SET crop_path=? WHERE obs_id=?",
                        (f"crops/obs_{obs_id}.jpg", obs_id))
    db.conn.commit()

    for cam in ("cam-A1", "cam-B1", "cam-C1"):
        frame = Image.new("RGB", (960, 480), (40, 40, 40))
        rows = db.conn.execute(
            "SELECT slot_id, grid_row, grid_col FROM slots WHERE camera_id=?", (cam,)).fetchall()
        for r in rows:
            last = db.conn.execute(
                "SELECT obs_id FROM observations WHERE slot_id=? ORDER BY obs_id DESC LIMIT 1",
                (r["slot_id"],)).fetchone()
            if last:
                path = crops_dir / f"obs_{last[0]}.jpg"
                if path.exists():
                    tile = Image.open(path).resize((320, 240))
                else:
                    tile = Image.new("RGB", (320, 240), (60, 60, 60))
            else:
                tile = Image.new("RGB", (320, 240), (60, 60, 60))
            frame.paste(tile, ((r["grid_col"] or 0) * 320, (r["grid_row"] or 0) * 240))
        fd = ImageDraw.Draw(frame)
        for x in (320, 640):
            fd.line([(x, 0), (x, 480)], fill=(255, 255, 255), width=1)
        fd.line([(0, 240), (960, 240)], fill=(255, 255, 255), width=1)
        fd.text((8, 8), f"{cam} SIMULATED FRAME", fill=(255, 255, 255))
        buf = io.BytesIO()
        frame.save(buf, format="JPEG", quality=82)
        rel, width, height = media.save_frame(buf.getvalue(), cam)
        db.add_frame(cam, rel, width, height, source="seed", simulated=True)
    db.conn.commit()


def _seed_annotation(db: InventoryDB, start: datetime) -> None:
    if db.conn.execute("SELECT COUNT(*) FROM annotation_sets").fetchone()[0]:
        return
    set_id = "set-1"
    db.conn.execute(
        "INSERT INTO annotation_sets(set_id,name,created_at) VALUES (?,?,?)",
        (set_id, "Label reading eval set v1", start.isoformat(timespec="seconds")))
    rows = db.conn.execute(
        """SELECT obs_id, reading_json, crop_path FROM observations
           WHERE crop_path IS NOT NULL ORDER BY obs_id LIMIT 4""").fetchall()
    for index, row in enumerate(rows):
        item_id = f"it-{index + 1}"
        reading = json.loads(row["reading_json"] or "{}")
        pallets = reading.get("pallets") or []
        count = reading.get("pallet_count")
        annotated = index < 2
        db.conn.execute(
            """INSERT INTO annotation_items(item_id,set_id,image_path,pallet_count,pallets_json,
                 notes,annotator,updated_at) VALUES (?,?,?,?,?,?,?,?)""",
            (item_id, set_id, row["crop_path"], count if annotated else None,
             json.dumps(pallets if annotated else []),
             None, "talha" if annotated else None,
             start.isoformat(timespec="seconds")))
    db.commit()


def _seed_chat(db: InventoryDB, start: datetime, now: datetime) -> None:
    if db.conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]:
        return
    convs = [
        ("conv-1", "Where is SKU-1001?", start + timedelta(minutes=20)),
        ("conv-2", "Damaged pallets this morning", start + timedelta(minutes=70)),
    ]
    for conv_id, title, created in convs:
        db.conn.execute(
            "INSERT INTO conversations(conv_id,title,created_by,created_at,updated_at) VALUES (?,?,?,?,?)",
            (conv_id, title, "talha", created.isoformat(timespec="seconds"),
             (created + timedelta(minutes=2)).isoformat(timespec="seconds")))
    user_ts = (start + timedelta(minutes=20)).isoformat(timespec="seconds")
    cur = db.conn.execute(
        "INSERT INTO messages(conv_id,role,content,references_json,created_at) VALUES (?,?,?,?,?)",
        ("conv-1", "user", "Where is SKU-1001 right now?", "[]", user_ts))
    user_msg = cur.lastrowid
    slots = [r[0] for r in db.conn.execute(
        "SELECT slot_id FROM slot_state WHERE sku='SKU-1001' AND occupied=1 ORDER BY slot_id")]
    refs = [{"type": "sku", "id": "SKU-1001", "label": SKUS["SKU-1001"]}] + [
        {"type": "slot", "id": s} for s in slots]
    answer = (f"SKU-1001 (Bottled water 500ml x24) is currently in {len(slots)} slots: "
              f"{', '.join(slots)}. Readings are from the latest committed state.")
    cur = db.conn.execute(
        """INSERT INTO messages(conv_id,role,content,references_json,usage_json,created_at)
           VALUES (?,?,?,?,?,?)""",
        ("conv-1", "assistant", answer, json.dumps(refs),
         json.dumps({"prompt_tokens": 912, "completion_tokens": 58}),
         (start + timedelta(minutes=20, seconds=4)).isoformat(timespec="seconds")))
    assistant_msg = cur.lastrowid
    db.conn.execute(
        """INSERT INTO tool_calls(call_id,msg_id,name,arguments_json,level,status,result_json,
             duration_ms,created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
        ("call_1", assistant_msg, "find_sku", json.dumps({"sku": "SKU-1001"}), "L0", "ok",
         f"{len(slots)} slots", 12, (start + timedelta(minutes=20, seconds=2)).isoformat(timespec="seconds")))
    db.conn.execute("UPDATE conversations SET updated_at=? WHERE conv_id='conv-1'",
                    ((start + timedelta(minutes=20, seconds=4)).isoformat(timespec="seconds"),))
    db.commit()


def _seed_alerts(db: InventoryDB, start: datetime) -> None:
    if db.conn.execute("SELECT COUNT(*) FROM alert_rules").fetchone()[0]:
        return
    ts = start.isoformat(timespec="seconds")
    rules = [
        ("rule-1", "Wrong location or damage", 1,
         {"event_types": ["WRONG_LOCATION", "DAMAGE_FLAGGED"], "severities": ["warn", "critical"],
          "zone_ids": [], "skus": []}, ["in_app", "slack"], 600),
        ("rule-2", "Read failures", 0,
         {"event_types": ["READ_FAILED"], "severities": [], "zone_ids": [], "skus": []},
         ["in_app"], 300),
    ]
    for rule_id, name, enabled, match, channels, cooldown in rules:
        db.conn.execute(
            """INSERT INTO alert_rules(rule_id,name,enabled,match_json,channels_json,cooldown_s,
                 created_at,updated_at) VALUES (?,?,?,?,?,?,?,?)""",
            (rule_id, name, enabled, json.dumps(match), json.dumps(channels), cooldown, ts, ts))

    titles = {
        "WRONG_LOCATION": ("Wrong location", "Pallet found in the wrong slot"),
        "DAMAGE_FLAGGED": ("Damage flagged", "A pallet has visible damage"),
        "READ_FAILED": ("Read failed", "The vision model could not read a slot"),
    }
    events = db.conn.execute(
        """SELECT event_id, slot_id, type, severity, detail_json, ts FROM events
           WHERE type IN ('WRONG_LOCATION','DAMAGE_FLAGGED','READ_FAILED')
           ORDER BY event_id DESC LIMIT 6""").fetchall()
    for index, event in enumerate(events):
        rule_id = "rule-2" if event["type"] == "READ_FAILED" else "rule-1"
        db.conn.execute(
            """INSERT INTO alert_deliveries(rule_id,event_id,channel,status,detail,ts)
               VALUES (?,?,?,?,?,?)""",
            (rule_id, event["event_id"], "in_app", "sent", None, event["ts"]))
        if index == 0:
            db.conn.execute(
                """INSERT INTO alert_deliveries(rule_id,event_id,channel,status,detail,ts)
                   VALUES (?,?,?,?,?,?)""",
                (rule_id, event["event_id"], "slack", "suppressed_shadow",
                 "rollout_mode=assisted, Slack not configured", event["ts"]))
        title, body = titles.get(event["type"], ("Alert", event["type"]))
        detail = json.loads(event["detail_json"] or "{}")
        summary = ", ".join(f"{k}={v}" for k, v in detail.items() if v is not None)
        db.conn.execute(
            """INSERT INTO notifications(event_id,title,body,severity,created_at,read_at)
               VALUES (?,?,?,?,?,?)""",
            (event["event_id"], f"{title}: {event['slot_id']}", summary or body,
             event["severity"], event["ts"], event["ts"] if index > 2 else None))
    db.commit()
