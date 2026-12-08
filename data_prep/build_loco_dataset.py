#!/usr/bin/env python3
"""Build a pallet-counting fine-tuning set from LOCO (Logistics Objects in Context).

LOCO's bounding boxes are NOT drawn on the photos. They live in the COCO json
(rgb/loco-all-v1.json in github.com/tum-fml/loco). This script reads that json and turns it into
crops whose label is exactly "how many pallets are in this crop".

Two stages, so the dataset is reproducible and the first stage needs no images:

  plan    annotations only -> recipe.jsonl (every crop: source image, window, count, boxes)
  render  recipe + your image folder -> cropped JPEGs, train/val jsonl and parquet, QA sheets, data card

  python build_loco_dataset.py plan   --coco loco/rgb/loco-all-v1.json --out data_out
  python build_loco_dataset.py render --recipe data_out/recipe.jsonl --dataset-root /path/to/dataset --out data_out
  python build_loco_dataset.py all    --coco ... --dataset-root ... --out data_out

Rules that define the labels (write these in the report):
  * Split by capture environment, not by image: train = subsets 2,3,5 ; val = subset 1 ; test = subset 4.
    Frames inside one environment are near-duplicates, so a random split would leak.
  * A pallet counts if >= 60% of its box lies inside the crop and it is not tiny relative to the crop.
  * A crop is REJECTED if any pallet is cut between 15% and 60% (ambiguous), or a counted-size box is tiny.
    Rejecting is safer than guessing, because a noisy label teaches the model to guess.
  * Positive crops are centred on pallets whose short side is >= --min-short px (default 96),
    so the pallet is big enough to see, similar to a pallet filling one slot of a fixed camera.
  * Hard negatives are centred on look-alikes (small load carriers, stillages, pallet trucks, forklifts)
    and kept only when they contain zero pallets. Background crops contain no pallet at all.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

SPLIT_OF_SUBSET = {"subset-1": "val", "subset-2": "train", "subset-3": "train", "subset-4": "test", "subset-5": "train"}
PALLET = "pallet"
OTHERS = ("small_load_carrier", "stillage", "pallet_truck", "forklift")
KINDS = ("positive", "confuser", "background")

PROMPT = (
    "You are the vision component of a warehouse inventory system. "
    "Count the pallets that are fully or mostly visible in this image. "
    "A pallet is the wooden or plastic base plus any load on it. "
    "Do not count stillages (steel cages), small load carriers (plastic crates and bins), forklifts or pallet trucks. "
    'Return only a JSON object of the form {"pallet_count": <integer>}.'
)


# ----------------------------------------------------------------------------- geometry
def area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def inter(a, b):
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def frac_inside(box, win):
    a = area(box)
    return inter(box, win) / a if a > 0 else 0.0


def iou(a, b):
    i = inter(a, b)
    u = area(a) + area(b) - i
    return i / u if u > 0 else 0.0


def short_side(b):
    return min(b[2] - b[0], b[3] - b[1])


def to_window_coords(box, win):
    """Box -> [x0,y0,x1,y1] normalised to the window and clipped to it."""
    ww, wh = win[2] - win[0], win[3] - win[1]
    x0, y0 = max(box[0], win[0]), max(box[1], win[1])
    x1, y1 = min(box[2], win[2]), min(box[3], win[3])
    return [round((x0 - win[0]) / ww, 4), round((y0 - win[1]) / wh, 4), round((x1 - win[0]) / ww, 4), round((y1 - win[1]) / wh, 4)]


# ----------------------------------------------------------------------------- annotations
def subset_of(path: str):
    for part in path.strip("/").split("/"):
        if part.startswith("subset-"):
            return part
    return None


def load_annotations(coco_path: str) -> list[dict]:
    d = json.load(open(coco_path))
    cats = {c["id"]: c["name"] for c in d["categories"]}
    ims: dict[int, dict] = {}
    for im in d["images"]:
        sub = subset_of(im["path"])
        if sub in SPLIT_OF_SUBSET:
            ims[im["id"]] = {"id": im["id"], "path": im["path"], "file_name": im["file_name"], "w": im["width"],
                             "h": im["height"], "subset": sub, "pallets": [], "others": []}
    for a in d["annotations"]:
        im = ims.get(a["image_id"])
        if im is None or a.get("iscrowd", 0):
            continue
        x, y, w, h = a["bbox"]
        box = (float(x), float(y), float(x + w), float(y + h))
        name = cats[a["category_id"]]
        if name == PALLET:
            im["pallets"].append(box)
        elif name in OTHERS:
            im["others"].append((name, box))
    return sorted(ims.values(), key=lambda i: i["id"])


# ----------------------------------------------------------------------------- windows
def make_window(anchor, W, H, rng, a, tight=False):
    bw, bh = anchor[2] - anchor[0], anchor[3] - anchor[1]
    cx, cy = (anchor[0] + anchor[2]) / 2, (anchor[1] + anchor[3]) / 2
    lo, hi = (a.margin_min * 0.9, 1.6) if tight else (a.margin_min, a.margin_max)
    side = max(bw, bh) * rng.uniform(lo, hi)
    aspect = rng.uniform(a.aspect_min, a.aspect_max)  # width / height
    ww, wh = side * math.sqrt(aspect), side / math.sqrt(aspect)
    ww, wh = min(max(ww, bw * 1.1), W), min(max(wh, bh * 1.1), H)
    cx += rng.uniform(-0.15, 0.15) * ww
    cy += rng.uniform(-0.15, 0.15) * wh
    x0 = min(max(cx - ww / 2, 0), W - ww)
    y0 = min(max(cy - wh / 2, 0), H - wh)
    return (round(x0), round(y0), round(x0 + ww), round(y0 + wh))


def make_background_window(W, H, rng, a):
    ww = W * rng.uniform(0.2, 0.5)
    wh = min(H, ww / rng.uniform(a.aspect_min, a.aspect_max))
    x0, y0 = rng.uniform(0, W - ww), rng.uniform(0, H - wh)
    return (round(x0), round(y0), round(x0 + ww), round(y0 + wh))


def evaluate_window(win, im, a):
    """-> (count, ambiguous, counted boxes in window coords, reason or None)."""
    wa = area(win)
    count, counted, reason = 0, [], None
    for b in im["pallets"]:
        f = frac_inside(b, win)
        if f >= a.inside_min:
            if area(b) / wa < a.tiny_frac:
                reason = "tiny pallet in window"
            else:
                count += 1
                counted.append(to_window_coords(b, win))
        elif f >= a.partial_min:
            reason = "pallet cut by window edge"
    return count, reason, counted


def others_in_window(win, im):
    out = []
    for name, b in im["others"]:
        if frac_inside(b, win) >= 0.3:
            out.append([name] + to_window_coords(b, win))
    return out


# ----------------------------------------------------------------------------- planning
def interleave(ims, rng):
    by = defaultdict(list)
    for im in ims:
        by[im["subset"]].append(im)
    for v in by.values():
        rng.shuffle(v)
    out = []
    while any(by.values()):
        for k in sorted(by):
            if by[k]:
                out.append(by[k].pop())
    return out


def count_quotas(quota, a):
    w = {int(k): float(v) for k, v in (kv.split(":") for kv in a.count_weights.split(","))}
    tot = sum(w.values())
    return {k: round(quota * v / tot) for k, v in w.items()}


def gen_kind(kind, quota, pool, rng, a, rejects):
    samples, used = [], defaultdict(list)
    cq, got = (count_quotas(quota, a) if kind == "positive" else {}), Counter()
    if kind == "positive":
        eligible = [im for im in pool if any(short_side(b) >= a.min_short for b in im["pallets"])]
        cap = a.cap_per_image
    elif kind == "confuser":
        eligible = [im for im in pool if any(short_side(b) >= a.min_short for _, b in im["others"])]
        cap = max(1, a.cap_per_image - 1)
    else:
        eligible, cap = list(pool), max(1, a.cap_per_image - 1)

    for pass_no in range(a.max_passes):
        relaxed = pass_no == a.max_passes - 1
        for im in interleave(eligible, rng):
            if len(samples) >= quota:
                return samples
            W, H = im["w"], im["h"]
            if kind == "background":
                anchors = [None] * 3
            elif kind == "positive":
                anchors = [b for b in im["pallets"] if short_side(b) >= a.min_short]
                rng.shuffle(anchors)
            else:
                anchors = [b for _, b in im["others"] if short_side(b) >= a.min_short]
                rng.shuffle(anchors)
            for anchor in anchors[: cap * 3]:
                for _try in range(a.tries):
                    if len(used[im["id"]]) >= cap or len(samples) >= quota:
                        break
                    win = make_background_window(W, H, rng, a) if anchor is None else make_window(anchor, W, H, rng, a, tight=(_try % 2 == 0))
                    ww, wh = win[2] - win[0], win[3] - win[1]
                    if max(ww, wh) < a.min_native_long:
                        rejects["window too small"] += 1
                        continue
                    count, reason, counted = evaluate_window(win, im, a)
                    if reason:
                        rejects[reason] += 1
                        continue
                    if kind == "positive" and not (1 <= count <= a.max_count):
                        rejects["count out of range"] += 1
                        continue
                    if kind == "positive" and not relaxed and got[count] >= cq.get(count, 0):
                        rejects["count quota full"] += 1
                        continue
                    if kind != "positive" and count != 0:
                        rejects["non-negative window"] += 1
                        continue
                    if any(iou(win, w) > 0.5 for w in used[im["id"]]):
                        rejects["overlaps earlier crop"] += 1
                        continue
                    used[im["id"]].append(win)
                    got[count] += 1
                    samples.append({"kind": kind, "subset": im["subset"], "path": im["path"], "file_name": im["file_name"],
                                    "img_w": W, "img_h": H, "win": list(win), "count": count, "counted": counted,
                                    "others": others_in_window(win, im)})
                    break
    return samples


def plan(a):
    t0 = time.time()
    ims = load_annotations(a.coco)
    rng = random.Random(a.seed)
    recipe, summary = [], {"seed": a.seed, "params": {k: v for k, v in vars(a).items() if k not in ("cmd", "func")}, "splits": {}}
    for split, n in (("train", a.train_n), ("val", a.val_n), ("test", a.test_n)):
        if n <= 0:
            continue
        pool = [im for im in ims if SPLIT_OF_SUBSET[im["subset"]] == split and (im["pallets"] or im["others"])]
        if a.limit_images:
            rng.shuffle(pool)
            pool = pool[: a.limit_images]
        quotas = {"positive": round(n * a.pos_frac), "confuser": round(n * a.conf_frac)}
        quotas["background"] = max(0, n - quotas["positive"] - quotas["confuser"])
        rejects, items = Counter(), []
        for kind in KINDS:
            items += gen_kind(kind, quotas[kind], pool, rng, a, rejects)
        rng.shuffle(items)
        for i, it in enumerate(items):
            it["id"] = f"{split}_{i:05d}"
            it["split"] = split
            recipe.append(it)
        summary["splits"][split] = {
            "requested": n, "built": len(items), "pool_images": len(pool),
            "by_kind": dict(Counter(i["kind"] for i in items)),
            "by_subset": dict(Counter(i["subset"] for i in items)),
            "count_hist": dict(sorted(Counter(i["count"] for i in items).items())),
            "source_images": len({i["path"] for i in items}),
            "rejected_windows": dict(rejects),
        }
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "recipe.jsonl", "w") as f:
        for r in recipe:
            f.write(json.dumps(r) + "\n")
    summary["recipe_sha256"] = hashlib.sha256((out / "recipe.jsonl").read_bytes()).hexdigest()
    json.dump(summary, open(out / "plan_summary.json", "w"), indent=2)
    print(json.dumps({k: v for k, v in summary["splits"].items()}, indent=2))
    print(f"wrote {len(recipe)} crops to {out/'recipe.jsonl'} in {time.time()-t0:.1f}s; sha256 {summary['recipe_sha256'][:12]}")


# ----------------------------------------------------------------------------- rendering
def resolve(root: Path, rec: dict, index: dict):
    parts = rec["path"].strip("/").split("/")
    if parts and parts[0] in (root.name, "dataset"):
        parts = parts[1:]
    cand = root.joinpath(*parts)
    if cand.is_file():
        return cand
    if not index:  # build once, lazily
        for p in root.rglob("*.jpg"):
            index.setdefault(p.name, []).append(p)
    hits = index.get(rec["file_name"], [])
    sub = [p for p in hits if rec["subset"] in str(p)]
    return (sub or hits or [None])[0]


def render(a):
    from PIL import Image, ImageDraw

    root, out = Path(a.dataset_root), Path(a.out)
    recipe = [json.loads(l) for l in open(a.recipe)]
    wanted = set(a.splits)
    recipe = [r for r in recipe if r["split"] in wanted]
    by_src = defaultdict(list)
    for r in recipe:
        by_src[r["path"]].append(r)
    index: dict = {}
    rows = defaultdict(list)          # split -> rows
    qa = defaultdict(list)            # split -> (thumb, caption)
    missing, mismatched, done = 0, 0, 0
    rng = random.Random(a.seed)
    for n, (path, recs) in enumerate(by_src.items(), 1):
        src = resolve(root, recs[0], index)
        if src is None:
            missing += len(recs)
            continue
        im = Image.open(src).convert("RGB")
        sx, sy = im.width / recs[0]["img_w"], im.height / recs[0]["img_h"]
        if abs(sx - 1) > 0.01 or abs(sy - 1) > 0.01:
            mismatched += 1
        for r in recs:
            x0, y0, x1, y1 = r["win"]
            crop = im.crop((round(x0 * sx), round(y0 * sy), round(x1 * sx), round(y1 * sy)))
            long_side = max(crop.size)
            scale = min(a.out_long / long_side, a.max_upscale)
            if abs(scale - 1) > 1e-6:
                crop = crop.resize((max(1, round(crop.width * scale)), max(1, round(crop.height * scale))), Image.LANCZOS)
            rel = f"images/{r['split']}/{r['id']}.jpg"
            (out / rel).parent.mkdir(parents=True, exist_ok=True)
            crop.save(out / rel, format="JPEG", quality=92)
            rows[r["split"]].append({"rec": r, "rel": rel, "size": crop.size, "scale": round(scale, 3)})
            done += 1
            if len(qa[r["split"]]) < 400 and rng.random() < 0.2:
                t = crop.copy()
                d = ImageDraw.Draw(t)
                for b in r["counted"]:
                    d.rectangle([b[0] * t.width, b[1] * t.height, b[2] * t.width, b[3] * t.height], outline=(0, 255, 0), width=3)
                for o in r["others"]:
                    d.rectangle([o[1] * t.width, o[2] * t.height, o[3] * t.width, o[4] * t.height], outline=(60, 120, 255), width=2)
                t.thumbnail((256, 256))
                qa[r["split"]].append((t, f"{r['id']} {r['kind'][:4]} n={r['count']}"))
        if n % 200 == 0:
            print(f"  {n}/{len(by_src)} source images, {done} crops")
    total = done + missing
    print(f"rendered {done} crops; missing source images for {missing}; size-mismatch images {mismatched}")
    if total and missing / total > 0.5:
        sys.exit("More than half the source images were not found. Check --dataset-root (it should contain subset-1 ... subset-5).")

    answer = lambda n: json.dumps({"pallet_count": n})
    for split, rs in rows.items():
        rs.sort(key=lambda x: x["rec"]["id"])
        with open(out / f"{split}.jsonl", "w") as f, open(out / f"{split}_meta.jsonl", "w") as fm:
            for x in rs:
                r = x["rec"]
                f.write(json.dumps({"id": r["id"], "image": x["rel"], "instruction": PROMPT, "output": answer(r["count"])}) + "\n")
                fm.write(json.dumps({"id": r["id"], "kind": r["kind"], "subset": r["subset"], "count": r["count"], "source": r["path"],
                                     "window": r["win"], "image_size": list(x["size"]), "scale": x["scale"]}) + "\n")
        if not a.no_parquet:
            try:
                from datasets import Dataset, Image as HFImage
                data = {"id": [], "image": [], "instruction": [], "output": []}
                for x in rs:
                    data["id"].append(x["rec"]["id"])
                    data["image"].append({"bytes": (out / x["rel"]).read_bytes(), "path": x["rel"]})
                    data["instruction"].append(PROMPT)
                    data["output"].append(answer(x["rec"]["count"]))
                Dataset.from_dict(data).cast_column("image", HFImage()).to_parquet(str(out / f"{split}.parquet"))
            except ImportError:
                print("  (skipping parquet: run `pip install datasets` and re-run render to get it)")
        items = qa[split][:20]
        if items:
            cols, cell = 5, 262
            rowsn = math.ceil(len(items) / cols)
            sheet = Image.new("RGB", (cols * cell, rowsn * (cell + 16)), "white")
            sd = ImageDraw.Draw(sheet)
            for i, (t, cap) in enumerate(items):
                cx, cy = (i % cols) * cell, (i // cols) * (cell + 16)
                sheet.paste(t, (cx + 3, cy + 16))
                sd.text((cx + 4, cy + 2), cap, fill=(0, 0, 0))
            (out / "qa").mkdir(exist_ok=True)
            sheet.save(out / "qa" / f"{split}_contact_sheet.jpg", quality=88)
    write_card(out, rows, a, missing, mismatched)


def write_card(out: Path, rows, a, missing, mismatched):
    try:
        import PIL
        pil = PIL.__version__
    except Exception:
        pil = "?"
    lines = ["# LOCO pallet-counting set: data card", "",
             f"- Source: LOCO (Mayershofer et al., 2020), annotations `rgb/loco-all-v1.json`, public-domain dedication.",
             f"- Built: {time.strftime('%Y-%m-%d %H:%M')}  |  seed {a.seed}  |  Pillow {pil}",
             f"- Recipe: `{a.recipe}` sha256 `{hashlib.sha256(Path(a.recipe).read_bytes()).hexdigest()[:16]}`",
             f"- Crop output: long side {a.out_long}px, upscaling capped at {a.max_upscale}x. Missing source images: {missing}. Size-mismatch images: {mismatched}.",
             "- Split by capture environment: train = subsets 2,3,5 ; val = subset 1 ; test = subset 4.",
             "- Label rule: a pallet counts if >= 60% of its box is inside the crop; crops with a pallet cut between 15% and 60%, or with a tiny pallet, are rejected.",
             "", "| split | crops | positive | confuser | background | count histogram |", "|---|---|---|---|---|---|"]
    for split, rs in rows.items():
        k = Counter(x["rec"]["kind"] for x in rs)
        h = dict(sorted(Counter(x["rec"]["count"] for x in rs).items()))
        lines.append(f"| {split} | {len(rs)} | {k['positive']} | {k['confuser']} | {k['background']} | {h} |")
    lines += ["", "Task prompt used for every sample:", "", f"> {PROMPT}", "",
              "Known limitation: LOCO boxes may not be exhaustive, so background crops can contain an unannotated pallet. Check the QA contact sheets."]
    (out / "dataset_card.md").write_text("\n".join(lines) + "\n")


# ----------------------------------------------------------------------------- cli
def add_plan_args(p):
    p.add_argument("--coco", required=True, help="path to loco-all-v1.json")
    p.add_argument("--train-n", type=int, default=3000)
    p.add_argument("--val-n", type=int, default=400)
    p.add_argument("--test-n", type=int, default=400)
    p.add_argument("--pos-frac", type=float, default=0.67)
    p.add_argument("--conf-frac", type=float, default=0.22)
    p.add_argument("--min-short", type=float, default=96, help="min short side (px) of an anchor box")
    p.add_argument("--max-count", type=int, default=6)
    p.add_argument("--count-weights", default="1:0.35,2:0.25,3:0.2,4:0.1,5:0.05,6:0.05",
                   help="target share of positive crops per pallet count (first passes strict, last pass relaxed)")
    p.add_argument("--cap-per-image", type=int, default=3)
    p.add_argument("--margin-min", type=float, default=1.25)
    p.add_argument("--margin-max", type=float, default=2.6)
    p.add_argument("--aspect-min", type=float, default=0.85)
    p.add_argument("--aspect-max", type=float, default=1.4)
    p.add_argument("--inside-min", type=float, default=0.60)
    p.add_argument("--partial-min", type=float, default=0.15)
    p.add_argument("--tiny-frac", type=float, default=0.02, help="box area / window area below this is 'tiny'")
    p.add_argument("--min-native-long", type=int, default=160)
    p.add_argument("--tries", type=int, default=6)
    p.add_argument("--max-passes", type=int, default=3)
    p.add_argument("--limit-images", type=int, default=0, help="smoke tests: only use N images per split")


def add_render_args(p):
    p.add_argument("--dataset-root", required=True, help="folder that contains subset-1 ... subset-5")
    p.add_argument("--splits", nargs="+", default=["train", "val"], choices=["train", "val", "test"])
    p.add_argument("--out-long", type=int, default=640)
    p.add_argument("--max-upscale", type=float, default=2.0)
    p.add_argument("--no-parquet", action="store_true")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p1 = sub.add_parser("plan"); add_plan_args(p1)
    p2 = sub.add_parser("render"); add_render_args(p2); p2.add_argument("--recipe", required=True)
    p3 = sub.add_parser("all"); add_plan_args(p3); add_render_args(p3)
    for p in (p1, p2, p3):
        p.add_argument("--out", required=True)
        p.add_argument("--seed", type=int, default=304)
    a = ap.parse_args(argv)
    if a.cmd == "plan":
        plan(a)
    elif a.cmd == "render":
        render(a)
    else:
        plan(a)
        a.recipe = str(Path(a.out) / "recipe.jsonl")
        render(a)


if __name__ == "__main__":
    main()
