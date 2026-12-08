"""Build a per-image manifest from LOCO's COCO annotations and assign an environment-level split.

  python make_manifest.py --coco loco/rgb/loco-all-v1.json --out loco_manifest.csv

Split rule (documented for the report): LOCO has 5 capture environments ("subsets").
Frames inside an environment are near-duplicates of each other, so a random image split leaks.
We split by environment: train = subsets 2,3,5 ; val = subset 1 ; test = subset 4.
The official LOCO files also mark subsets 1 and 4 as validation and 2, 3, 5 as training;
we further hold out subset 4 as a test set that is only evaluated once.
"""
import argparse, collections, csv, json

SPLIT = {"subset-1": "val", "subset-2": "train", "subset-3": "train", "subset-4": "test", "subset-5": "train"}

def bucket(n):
    return "0" if n == 0 else "1" if n == 1 else "2-3" if n <= 3 else "4-8" if n <= 8 else "9-20" if n <= 20 else "21+"

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--coco", required=True)
    ap.add_argument("--out", default="loco_manifest.csv")
    a = ap.parse_args()
    d = json.load(open(a.coco))
    cats = {c["id"]: c["name"] for c in d["categories"]}
    per = collections.defaultdict(collections.Counter)
    for an in d["annotations"]:
        per[an["image_id"]][cats[an["category_id"]]] += 1
    cols = ["image_id", "file_name", "path", "subset", "session", "camera", "width", "height",
            "n_pallet", "n_small_load_carrier", "n_stillage", "n_pallet_truck", "n_forklift", "pallet_bucket", "split"]
    rows = []
    for im in d["images"]:
        parts = im["path"].strip("/").split("/")          # dataset/subset-N/[session/[camera...]/]file ; depth varies
        subset = parts[1]
        session = parts[2] if len(parts) > 3 else ""
        camera = "/".join(parts[3:-1]) if len(parts) > 4 else ""
        c = per[im["id"]]
        rows.append([im["id"], im["file_name"], im["path"], subset, session, camera, im["width"], im["height"],
                     c["pallet"], c["small_load_carrier"], c["stillage"], c["pallet_truck"], c["forklift"],
                     bucket(c["pallet"]), SPLIT[subset]])
    with open(a.out, "w", newline="") as f:
        w = csv.writer(f); w.writerow(cols); w.writerows(rows)
    s = collections.Counter(r[-1] for r in rows)
    print(f"wrote {len(rows)} rows to {a.out}; split sizes {dict(s)}")

if __name__ == "__main__":
    main()
