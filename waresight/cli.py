"""Command line entry point:  python -m waresight.cli <command> [--mock]"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time

from PIL import Image

from .agent import ChatAgent
from .config import PROJECT_ROOT, Settings, make_client
from .db import InventoryDB
from .pallet_reader import PalletReader
from .pipeline import process_frame
from .tracker import SlotTracker

DEMO_SKUS = {"SKU-1001": "Bottled water 500ml x24", "SKU-2002": "Paper towels x12", "SKU-3003": "Canned tomatoes x48"}


def seed_demo(db: InventoryDB) -> None:
    """Two aisles, one camera each, three bays x one level per camera (ROIs split the frame in thirds)."""
    for sku, name in DEMO_SKUS.items():
        db.upsert_sku(sku, name)
    for aisle in ("A", "B"):
        cam = f"cam-{aisle}"
        db.add_camera(cam, aisle, f"Fixed camera facing aisle {aisle}")
        for bay in (1, 2, 3):
            x0 = (bay - 1) / 3
            db.add_slot(f"{aisle}-{bay:02d}-1", cam, aisle, bay, 1, roi=(x0, 0, x0 + 1 / 3, 1),
                        expected_sku="SKU-1001" if aisle == "A" else None)


def connection_hint(endpoint) -> str:
    """Explain the most common failure: nothing listening at the configured URL."""
    hint = (f"Could not reach the model server at {endpoint.base_url} (model={endpoint.model}).\n"
            f"  Check that llama-server is running and that WARESIGHT_BASE_URL points at it, e.g.\n"
            f"    export WARESIGHT_BASE_URL=http://<host>:8080/v1 WARESIGHT_MODEL=<served id>\n"
            f"  or put those two lines in {PROJECT_ROOT / '.env'}. `python -m waresight.cli check` "
            f"tests the connection.")
    return hint


def check_connection(settings) -> int:
    """List what the server actually serves so a wrong model id is obvious."""
    import urllib.error
    import urllib.request

    status = 0
    for role in ("vision", "agent"):
        endpoint = endpoint_for(settings, role)
        url = endpoint.base_url.rstrip("/") + "/models"
        print(f"{role:6s} {endpoint.base_url} model={endpoint.model!r}", end=" -> ")
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                payload = json.loads(resp.read().decode() or "{}")
            served = [m.get("id") or m.get("model") for m in payload.get("data", payload.get("models", []))]
            ok = endpoint.model in served
            print(f"OK, serves {served[:6]}" if ok else f"reachable, but {endpoint.model!r} not in {served[:6]}")
            status = status or (0 if ok else 2)
        except urllib.error.URLError as exc:
            print(f"UNREACHABLE ({exc.reason})")
            status = status or 3
        except (ValueError, OSError, KeyError) as exc:
            print(f"bad response ({type(exc).__name__}: {exc})")
            status = status or 3
    return status


def endpoint_for(settings, role: str):
    return settings.vision if role == "vision" else settings.agent


def blank_frame(shade: int = 128) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (900, 300), (shade, shade, shade)).save(buf, format="JPEG")
    return buf.getvalue()


def build(args):
    s = Settings.from_env()
    if args.mock:
        from .mock import MockOpenAI
        vclient = aclient = MockOpenAI()
        print("** MOCK MODE: readings are simulated, not model output **", file=sys.stderr)
    else:
        print(f"vision: {s.vision.base_url} model={s.vision.model}", file=sys.stderr)
        print(f"agent:  {s.agent.base_url} model={s.agent.model}", file=sys.stderr)
        vclient, aclient = make_client(s.vision), make_client(s.agent)
    db = InventoryDB(args.db or s.db_path)
    return s, vclient, aclient, db


def main(argv=None):
    ap = argparse.ArgumentParser(prog="waresight")
    ap.add_argument("command", choices=["seed", "read", "ingest", "chat", "status", "demo", "check"])
    ap.add_argument("image", nargs="?")
    ap.add_argument("--camera", default="cam-A")
    ap.add_argument("--db")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--parallel", type=int, default=0, help="concurrent slot reads (<= server parallel slots)")
    args = ap.parse_args(argv)
    s, vclient, aclient, db = build(args)
    reader = PalletReader(vclient, s.vision.model, s.vision.temperature, s.max_image_side,
                          extra_body=s.vision.extra_body, max_tokens=s.vision.max_tokens)
    workers = args.parallel or s.parallel_reads

    def make_agent():
        return ChatAgent(aclient, s.agent.model, db, temperature=s.agent.temperature,
                         extra_body=s.agent.extra_body, max_tokens=s.agent.max_tokens)
    tracker = SlotTracker(db, s.commit_streak, s.min_confidence)

    if args.command == "check":
        sys.exit(check_connection(s))
    elif args.command == "seed":
        seed_demo(db); print("seeded demo cameras, slots and SKUs")
    elif args.command == "read":
        res = reader.read(open(args.image, "rb").read())
        print(res.reading.model_dump_json(indent=2) if res.ok else f"FAILED: {res.error}")
        print(f"latency={res.latency_s:.2f}s attempts={res.attempts} warnings={res.warnings}", file=sys.stderr)
        if not res.ok:
            print(connection_hint(s.vision), file=sys.stderr)
            sys.exit(1)
    elif args.command == "ingest":
        t0 = time.perf_counter()
        outs = process_frame(db, reader, tracker, args.camera, open(args.image, "rb").read(), args.image, workers)
        for o in outs:
            print(o.slot_id, f"{o.latency_s:.1f}s", "->", (o.result.status, o.result.events) if o.result else f"READ FAILED {o.error}")
        print(f"frame wall time {time.perf_counter() - t0:.1f}s for {len(outs)} slots (workers={workers})", file=sys.stderr)
    elif args.command == "status":
        print(json.dumps(db.summary(), indent=2))
    elif args.command == "chat":
        agent = make_agent()
        print("WareSight assistant. Ctrl-D to exit.")
        for line in sys.stdin:
            print(agent.ask(line.strip()))
    elif args.command == "demo":
        seed_demo(db)
        for shade in (100, 100, 100):   # three frames; with --mock the same crops give the same reading
            for o in process_frame(db, reader, tracker, "cam-A", blank_frame(shade), f"demo-{shade}", workers):
                print(o.slot_id, o.result.status, o.result.events)
        print(json.dumps(db.summary(), indent=2))
        print(make_agent().ask("How many slots are occupied?"))


if __name__ == "__main__":
    main()
