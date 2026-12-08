"""Run the pallet reader on a folder of labelled images and record what it actually outputs.

Per image: N repeated reads (consistency at temperature 0 + latency), token counts, the parsed
reading, and an optional check against a small truth file. With --db every successful read is also
pushed through the tracker into a SQLite file, then the file is re-opened to show it persisted.

  python -m eval.run_images --images labelled/ --repeat 5 --out results/run1.json
  python -m eval.run_images --images labelled/ --truth truth.json --db results/demo.db

truth.json (optional, only the fields you know):
  {"img1.jpg": {"pallet_count": 2, "skus": ["AB-1234"]}, "img2.jpg": {"pallet_count": 1}}
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from waresight.config import Settings, make_client
from waresight.db import InventoryDB
from waresight.pallet_reader import PalletReader
from waresight.tracker import SlotTracker

EXTS = {".jpg", ".jpeg", ".png", ".webp"}


class UsageClient:
    """Wraps an OpenAI-style client and remembers token usage of the last call."""

    def __init__(self, inner):
        self.inner, self.usage = inner, None
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        resp = self.inner.chat.completions.create(**kw)
        u = getattr(resp, "usage", None)
        self.usage = (getattr(u, "prompt_tokens", None), getattr(u, "completion_tokens", None)) if u else None
        return resp


def norm(s: str) -> str:
    return "".join(ch for ch in s.upper() if ch.isalnum())


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--images", required=True)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--truth")
    ap.add_argument("--db", help="also ingest each read into this SQLite file")
    ap.add_argument("--out", default="results/run_images.json")
    ap.add_argument("--pp", type=float, help="server prompt tokens/s, for the latency sanity check")
    ap.add_argument("--tg", type=float, help="server decode tokens/s, for the latency sanity check")
    ap.add_argument("--no-warmup", action="store_true")
    ap.add_argument("--mock", action="store_true", help="plumbing check only, output is simulated")
    a = ap.parse_args(argv)

    s = Settings.from_env()
    if a.mock:
        from waresight.mock import MockOpenAI
        inner = MockOpenAI()
    else:
        inner = make_client(s.vision)
    client = UsageClient(inner)
    reader = PalletReader(client, s.vision.model, s.temperature, s.max_image_side,
                          extra_body=s.vision.extra_body, max_tokens=s.vision.max_tokens)
    files = sorted(p for p in Path(a.images).iterdir() if p.suffix.lower() in EXTS)
    truth = json.load(open(a.truth)) if a.truth else {}
    if not files:
        raise SystemExit(f"no images in {a.images}")

    if not a.no_warmup:                      # first request pays one-off server costs, so keep it out of the numbers
        reader.read(files[0].read_bytes())

    db = tracker = None
    if a.db:
        os.makedirs(os.path.dirname(a.db) or ".", exist_ok=True)
        db = InventoryDB(a.db)
        tracker = SlotTracker(db, s.commit_streak, s.min_confidence)
        db.add_camera("cam-test", "T", "labelled test images")

    rows, all_lat = [], []
    for f in files:
        data = f.read_bytes()
        if db:
            db.add_slot(f"T-{f.stem}", "cam-test", "T", 1, 1, capacity=10)
        runs = []
        for _ in range(a.repeat):
            res = reader.read(data)
            pt, ct = client.usage or (None, None)
            run = {"ok": res.ok, "latency_s": round(res.latency_s, 2), "attempts": res.attempts,
                   "prompt_tokens": pt, "completion_tokens": ct, "error": res.error}
            if res.ok:
                r = res.reading
                run["reading"] = r.model_dump()
                all_lat.append(res.latency_s)
                if tracker:
                    run["tracker_status"] = tracker.ingest(f"T-{f.stem}", r, f.name).status
            runs.append(run)

        good = [r for r in runs if r["ok"]]
        counts = [r["reading"]["pallet_count"] for r in good]
        skus = [sorted(p["sku"] for p in r["reading"]["pallets"] if p["sku"]) for r in good]
        row = {"image": f.name, "reads_ok": f"{len(good)}/{a.repeat}",
               "counts": counts, "consistent": len({json.dumps(x) for x in skus}) <= 1 and len(set(counts)) <= 1,
               "median_latency_s": round(statistics.median(r["latency_s"] for r in good), 2) if good else None,
               "prompt_tokens": good[-1]["prompt_tokens"] if good else None,
               "completion_tokens": good[-1]["completion_tokens"] if good else None,
               "first_reading": good[0]["reading"] if good else None, "runs": runs}
        t = truth.get(f.name)
        if t and good:
            pred_skus = {norm(x) for x in skus[0]}
            if "pallet_count" in t:
                row["count_correct"] = counts[0] == t["pallet_count"]
            if "skus" in t:
                row["labelled_sku_correct"] = all(norm(x) in pred_skus for x in t["skus"])
                row["extra_skus_for_manual_check"] = sorted(pred_skus - {norm(x) for x in t["skus"]})
        if a.pp and a.tg and row["prompt_tokens"] and row["completion_tokens"]:
            row["expected_latency_s"] = round(row["prompt_tokens"] / a.pp + row["completion_tokens"] / a.tg, 2)
        rows.append(row)
        print(f"{f.name:30s} ok={row['reads_ok']} counts={counts} consistent={row['consistent']} "
              f"median={row['median_latency_s']}s tokens(in/out)={row['prompt_tokens']}/{row['completion_tokens']}"
              + (f" expected={row['expected_latency_s']}s" if "expected_latency_s" in row else "")
              + (f" count_ok={row['count_correct']}" if "count_correct" in row else "")
              + (f" sku_ok={row['labelled_sku_correct']}" if "labelled_sku_correct" in row else ""))

    summary = {"model": s.vision.model, "thinking_extra_body": s.vision.extra_body, "max_image_side": s.max_image_side,
               "max_tokens": s.vision.max_tokens, "images": len(files), "repeat": a.repeat,
               "median_latency_s": round(statistics.median(all_lat), 2) if all_lat else None,
               "max_latency_s": round(max(all_lat), 2) if all_lat else None,
               "all_consistent": all(r["consistent"] for r in rows), "mock": a.mock}
    if db:
        db.close()
        fresh = InventoryDB(a.db)            # new connection to the file: proves the rows were persisted
        summary["db"] = {t: fresh.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                         for t in ("slots", "slot_state", "observations", "events")}
        summary["db_status_counts"] = {r[0]: r[1] for r in fresh.conn.execute(
            "SELECT status, COUNT(*) FROM observations GROUP BY status")}
        fresh.close()
    print(json.dumps(summary, indent=2))
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    json.dump({"summary": summary, "rows": rows}, open(a.out, "w"), indent=2)


if __name__ == "__main__":
    main()
