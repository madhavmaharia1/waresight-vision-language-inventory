#!/usr/bin/env python3
"""Measure end-to-end and per-read latency of the production pipeline.

Writes a timestamped JSON record to `results/metrics/` so runs can be compared as the server
configuration changes (quantisation, `-np`, MTP, context length).

    python -m tools.measure_metrics --api http://127.0.0.1:8020/api/v1 --label mtp-np8-ctx64k
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

OUT = Path("results/metrics")


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(p * (len(ordered) - 1))))
    return round(ordered[idx], 3)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://127.0.0.1:8020/api/v1")
    ap.add_argument("--label", required=True, help="short name for this configuration")
    ap.add_argument("--images", default="dataset/generated/production")
    ap.add_argument("--cameras", type=int, default=0, help="0 = every camera, otherwise a sample")
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--note", default="")
    a = ap.parse_args(argv)

    cameras = httpx.get(f"{a.api}/cameras", timeout=30).json()
    images = sorted(Path(a.images).glob("*.jpg"))
    if a.cameras:
        images = images[: a.cameras]

    health = httpx.get(f"{a.api}/health", timeout=30).json()
    models = httpx.get(f"{a.api}/system/models", timeout=30).json()

    frames, slot_latency = [], []
    t_start = time.perf_counter()
    for path in images:
        camera = path.stem
        t0 = time.perf_counter()
        for _ in range(a.repeat):
            with path.open("rb") as fh:
                r = httpx.post(f"{a.api}/cameras/{camera}/frames",
                               files={"file": (path.name, fh, "image/jpeg")}, timeout=1800)
            if r.status_code == 429:
                time.sleep(float(r.headers.get("retry-after", 5) or 5))
                continue
            if r.status_code != 202:
                print(f"  {camera}: HTTP {r.status_code}")
                continue
            job_id = r.json()["job_id"]
            while True:
                job = httpx.get(f"{a.api}/jobs/{job_id}", timeout=60).json()
                if job["status"] in {"done", "failed", "cancelled"}:
                    break
                time.sleep(0.25)
            for outcome in job.get("outcomes", []):
                if outcome.get("latency_s") is not None:
                    slot_latency.append(float(outcome["latency_s"]))
        wall = time.perf_counter() - t0
        frames.append(wall)
        print(f"  {camera}: {wall:.1f}s ({(1 / wall) if wall else 0:.3f} frame/s)")
    total = time.perf_counter() - t_start

    record = {
        "label": a.label,
        "measured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": a.note,
        "config": {
            "mock_mode": health.get("mock_mode"),
            "models": [{k: m.get(k) for k in ("role", "model", "status", "latency_ms")}
                       for m in models] if isinstance(models, list) else models,
        },
        # "frames" counts cameras (one wall-clock sample each); slot_reads counts individual crops sent
        # to the VLM. Do not call the per-camera figure "per frame": it covers two uploads and eight reads.
        "cameras": len(frames),
        "uploads_per_camera": a.repeat,
        "uploads": len(frames) * a.repeat,
        "slot_reads": len(slot_latency),
        "wall": {
            "total_s": round(total, 2),
            "per_camera_s": round(statistics.mean(frames), 3) if frames else None,
            "frames_per_s": round(len(frames) / total, 4) if total else None,
            "per_slot_s": round(total / len(slot_latency), 3) if slot_latency else None,
        },
        "slot_read_s": {
            "median": round(statistics.median(slot_latency), 3) if slot_latency else None,
            "mean": round(statistics.mean(slot_latency), 3) if slot_latency else None,
            "p95": _pct(slot_latency, 0.95),
            "min": round(min(slot_latency), 3) if slot_latency else None,
            "max": round(max(slot_latency), 3) if slot_latency else None,
        },
    }
    OUT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = OUT / f"{stamp}_{a.label}.json"
    path.write_text(json.dumps(record, indent=1))
    print(json.dumps(record, indent=2))
    print(f"\nwrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
