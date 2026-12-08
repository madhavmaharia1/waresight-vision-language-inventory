"""Evaluate VLM pallet counting against LOCO ground truth (COCO-format boxes).

Ground truth: number of 'pallet' boxes per image, from the public LOCO dataset (Mayershofer et al.,
2020; github.com/tum-fml/loco, annotations in rgb/loco-all-v1.json).

Known limitation, state it in the report: LOCO boxes are not guaranteed exhaustive in dense scenes,
so GT can undercount. We therefore (a) keep only images with 1..--max-gt pallets, and (b) recommend
manually verifying a sample of the images where model and GT disagree.

Usage:
  python -m eval.evaluate_loco --manifest data_prep/loco_manifest.csv --split val --images loco --n 50 --out results/loco_eval.json
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from waresight.config import Settings, make_client
from waresight.pallet_reader import PalletReader


def load_pallet_counts(coco_path: str, category_name: str = "pallet") -> dict[str, int]:
    """Map image file_name -> number of boxes of the given category."""
    coco = json.load(open(coco_path))
    cat_ids = {c["id"] for c in coco["categories"] if c["name"].strip().lower() == category_name}
    if not cat_ids:
        names = [c["name"] for c in coco["categories"]]
        raise SystemExit(f"category '{category_name}' not found; categories are {names}")
    counts: dict[int, int] = {}
    for a in coco["annotations"]:
        if a["category_id"] in cat_ids and not a.get("iscrowd", 0):
            counts[a["image_id"]] = counts.get(a["image_id"], 0) + 1
    return {im["file_name"]: counts[im["id"]] for im in coco["images"] if im["id"] in counts}


def select_from_manifest(manifest_csv: str, split: str, max_gt: int) -> list[dict]:
    """Rows of the split manifest (data_prep/make_manifest.py) with 1..max_gt pallets in the chosen split."""
    import csv
    out = []
    for r in csv.DictReader(open(manifest_csv)):
        n = int(r["n_pallet"])
        if r["split"] == split and 1 <= n <= max_gt:
            out.append({"file": r["file_name"], "path": r["path"], "gt": n, "subset": r["subset"]})
    return out


def build_index(root: str) -> dict[str, str]:
    """file name -> full path for everything under root (one walk, then O(1) lookups)."""
    idx: dict[str, str] = {}
    for dp, _, fns in os.walk(root):
        for fn in fns:
            idx.setdefault(fn, os.path.join(dp, fn))
    return idx


def resolve_image(root: str, idx: dict[str, str], row: dict) -> str | None:
    """Try the manifest path under root, then the bare file name, then comma/dot variants of the name."""
    rel = row["path"].lstrip("/")
    for cand in (os.path.join(root, rel), os.path.join(root, rel.split("/", 1)[-1])):
        if os.path.isfile(cand):
            return cand
    name = row["file"]
    for n in (name, name.replace(",", "."), name.replace(".", ",", 1)):
        if n in idx:
            return idx[n]
    return None


def count_metrics(pairs: list[tuple[int, int]]) -> dict:
    """pairs = [(ground_truth, predicted)]."""
    if not pairs:
        return {"n": 0}
    err = [p - g for g, p in pairs]
    out = {
        "n": len(pairs),
        "mae": round(statistics.mean(abs(e) for e in err), 3),
        "mean_signed_error": round(statistics.mean(err), 3),   # <0 means the model undercounts
        "exact_match": round(sum(e == 0 for e in err) / len(err), 3),
        "within_1": round(sum(abs(e) <= 1 for e in err) / len(err), 3),
    }
    buckets = {"1": (1, 1), "2-3": (2, 3), "4+": (4, 10**6)}
    out["by_gt_count"] = {}
    for name, (lo, hi) in buckets.items():
        sub = [abs(p - g) for g, p in pairs if lo <= g <= hi]
        if sub:
            out["by_gt_count"][name] = {"n": len(sub), "mae": round(statistics.mean(sub), 3)}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--coco", help="LOCO COCO json (use this OR --manifest)")
    ap.add_argument("--manifest", help="loco_manifest.csv from data_prep/make_manifest.py")
    ap.add_argument("--split", default="val", choices=["train", "val", "test"],
                    help="manifest split to evaluate. Keep 'test' for the final run only")
    ap.add_argument("--images", required=True, help="directory containing the image files")
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--max-gt", type=int, default=8)
    ap.add_argument("--seed", type=int, default=304)
    ap.add_argument("--out", default="results/loco_eval.json")
    a = ap.parse_args(argv)

    s = Settings.from_env()
    reader = PalletReader(make_client(s.vision), s.vision.model, s.temperature, s.max_image_side,
                          extra_body=s.vision.extra_body, max_tokens=s.vision.max_tokens)
    if a.manifest:
        sel = select_from_manifest(a.manifest, a.split, a.max_gt)
        random.Random(a.seed).shuffle(sel)
        idx = build_index(a.images)
        chosen = []
        for r in sel:
            full = resolve_image(a.images, idx, r)
            if full:
                chosen.append({"file": r["file"], "full": full, "gt": r["gt"], "subset": r["subset"]})
            if len(chosen) >= a.n:
                break
    elif a.coco:
        gt = {f: c for f, c in load_pallet_counts(a.coco).items() if 1 <= c <= a.max_gt}
        files = sorted(gt)
        random.Random(a.seed).shuffle(files)
        chosen = [{"file": f, "full": str(Path(a.images) / f), "gt": gt[f], "subset": ""}
                  for f in files if (Path(a.images) / f).exists()][: a.n]
    else:
        raise SystemExit("give --manifest (preferred) or --coco")
    if not chosen:
        raise SystemExit("no annotated images found under --images; check paths")

    rows, pairs = [], []
    for i, c in enumerate(chosen, 1):
        res = reader.read(Path(c["full"]).read_bytes())
        pred = res.reading.pallet_count if res.ok else None
        rows.append({"file": c["file"], "subset": c["subset"], "gt": c["gt"], "pred": pred,
                     "latency_s": round(res.latency_s, 2), "attempts": res.attempts,
                     "warnings": res.warnings, "error": res.error})
        if pred is not None:
            pairs.append((c["gt"], pred))
        print(f"[{i}/{len(chosen)}] {c['file']} gt={c['gt']} pred={pred} ({res.latency_s:.1f}s)")

    lat = [r["latency_s"] for r in rows]
    summary = {"model": s.vision.model, "endpoint": s.vision.base_url, "extra_body": s.vision.extra_body,
               "max_tokens": s.vision.max_tokens, "max_image_side": s.max_image_side, "split": a.split if a.manifest else "coco-all", "seed": a.seed, "max_gt": a.max_gt, "requested_n": a.n,
               "parse_failures": sum(r["pred"] is None for r in rows),
               "latency_s_median": round(statistics.median(lat), 2), **count_metrics(pairs)}
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    json.dump({"summary": summary, "rows": rows}, open(a.out, "w"), indent=2)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
