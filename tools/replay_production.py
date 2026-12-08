#!/usr/bin/env python3
"""Replay the production POV images through the real ingest API and report what the ledger says.

Each image is one camera with four quadrant slots. Every frame is uploaded `--repeat` times so the
tracker's commit streak is satisfied (default 2). Then the committed slot states are printed per camera
and compared with an optional ground-truthelded by hand.

Usage:
    python -m tools.replay_production --api http://127.0.0.1:8000/api/v1 \
        --images dataset/generated/production --repeat 2 [--truth truth.json] [--out results/prod.json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import httpx


def load_camera_map(api: str) -> dict[str, str]:
    """image stem -> camera_id, built once from the provisioned cameras."""
    try:
        cameras = httpx.get(f"{api}/cameras", timeout=30).json()
    except Exception:
        return {}
    out = {}
    for cam in cameras:
        cid = cam.get("camera_id", "")
        # provisioned ids look like "cam-A1-normal1_1" or "cam-A-case-allemptyslots_1";
        # the image stem is everything after the last "case-" or after the second dash.
        out.setdefault(cid, cid)
    return out


def upload(api: str, camera: str, path: Path, repeat: int, timeout: float) -> list[dict]:
    jobs = []
    for _ in range(repeat):
        # The API rate-limits uploads per user; a bulk replay must wait rather than fail.
        for attempt in range(12):
            with path.open("rb") as fh:
                r = httpx.post(f"{api}/cameras/{camera}/frames",
                               files={"file": (path.name, fh, "image/jpeg")}, timeout=timeout)
            if r.status_code != 429:
                break
            wait = float(r.headers.get("retry-after", "5") or 5)
            time.sleep(wait)
        if r.status_code != 202:
            print(f"  upload failed for {camera}: HTTP {r.status_code} {r.text[:200]}")
            return jobs
        job = r.json()
        jobs.append(job)
        deadline = time.time() + timeout
        while time.time() < deadline:
            j = httpx.get(f"{api}/jobs/{job['job_id']}", timeout=30).json()
            if j["status"] in {"done", "failed", "cancelled"}:
                jobs[-1] = j
                break
            time.sleep(0.5)
    return jobs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default=os.environ.get("WARESIGHT_API", "http://127.0.0.1:8000/api/v1"))
    ap.add_argument("--images", default="dataset/generated/production")
    ap.add_argument("--camera-prefix", default="", help="legacy: prefix if the stem is not the camera id")
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--timeout", type=float, default=600)
    ap.add_argument("--truth", help="optional JSON: {camera_name: {slot_index: {occupied, load_state, sku}}}")
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    camera_map = load_camera_map(a.api)
    images = sorted(Path(a.images).glob("*.jpg"))
    if not images:
        print(f"No JPEGs in {a.images}", file=sys.stderr)
        return 2
    truth = json.loads(Path(a.truth).read_text()) if a.truth else {}

    results, failures = [], 0
    for path in images:
        name = path.stem
        camera = camera_map.get(name) or name   # the file stem IS the camera id
        t0 = time.perf_counter()
        jobs = upload(a.api, camera, path, a.repeat, a.timeout)
        wall = time.perf_counter() - t0
        if not jobs:
            failures += 1
            continue
        jobs, wall = jobs, round(wall, 1)
        slots = httpx.get(f"{a.api}/slots?limit=500", timeout=60).json()["items"]
        mine = [s for s in slots if s["slot_id"].startswith(f"{name}-")]
        mine.sort(key=lambda s: s["slot_id"])
        row = {"camera": camera, "image": str(path), "wall_s": wall,
               "jobs": [{"id": j["job_id"], "status": j["status"], "progress": j.get("progress")} for j in jobs],
               "slots": [{"slot_id": s["slot_id"], "status": s["state"]["status"],
                          "load_state": s["state"]["load_state"], "sku": s["state"]["sku"],
                          "damage": s["state"]["damage"], "flags": s["flags"]} for s in mine]}
        results.append(row)

        print(f"\n{name}  ({wall}s)")
        for slot in row["slots"]:
            idx = slot["slot_id"].rsplit("-", 1)[-1]
            got = f"{slot['status']}/{slot['load_state'] or '-'}"
            exp = truth.get(name, {}).get(idx)
            if exp:
                want = f"{'occupied' if exp.get('occupied') else 'empty'}/{exp.get('load_state') or '-'}"
                mark = "ok " if (slot["status"] == ("occupied" if exp.get("occupied") else "empty")) else "MISS"
                print(f"  [{mark}] {slot['slot_id']:22s} got {got:28s} want {want}")
            else:
                print(f"  [   ] {slot['slot_id']:22s} {got}")

    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps({"results": results, "failures": failures}, indent=1))
        print(f"\nwrote {a.out}")
    print(f"\n{len(results)} cameras replayed, {failures} failed")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
