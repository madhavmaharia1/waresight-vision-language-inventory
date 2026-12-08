import json
from argparse import Namespace

from PIL import Image

from data_prep import build_loco_dataset as b


def coco(tmp_path):
    """Two environments, a few pallets and a stillage, with images of the real size."""
    d = {"categories": [{"id": 1, "name": "pallet"}, {"id": 2, "name": "stillage"}],
         "images": [], "annotations": []}
    aid = 0
    for i, sub in enumerate(["subset-2", "subset-1"]):
        for k in range(6):
            iid = i * 10 + k
            d["images"].append({"id": iid, "path": f"/dataset/{sub}/s{k}/cam/{iid}.jpg", "file_name": f"{iid}.jpg", "width": 1280, "height": 720})
            for j in range(3):
                aid += 1
                d["annotations"].append({"id": aid, "image_id": iid, "category_id": 1, "bbox": [100 + 350 * j, 200, 220, 200]})
            aid += 1
            d["annotations"].append({"id": aid, "image_id": iid, "category_id": 2, "bbox": [60, 450, 200, 200]})
    p = tmp_path / "c.json"
    p.write_text(json.dumps(d))
    return p


def args(**kw):
    base = dict(coco="", train_n=20, val_n=10, test_n=0, pos_frac=0.6, conf_frac=0.25, min_short=96, max_count=6,
                count_weights="1:0.5,2:0.3,3:0.2", cap_per_image=3, margin_min=1.25, margin_max=2.6, aspect_min=0.85,
                aspect_max=1.4, inside_min=0.6, partial_min=0.15, tiny_frac=0.02, min_native_long=160, tries=6,
                max_passes=3, limit_images=0, seed=1, out="")
    base.update(kw)
    return Namespace(**base)


def test_geometry():
    assert b.frac_inside((0, 0, 10, 10), (5, 0, 15, 10)) == 0.5
    assert b.subset_of("/dataset/subset-4/2020-01-16_16/RealSense/color/0/x.jpg") == "subset-4"


def test_split_is_by_environment(tmp_path):
    b.plan(args(coco=str(coco(tmp_path)), out=str(tmp_path / "o")))
    recs = [json.loads(l) for l in open(tmp_path / "o" / "recipe.jsonl")]
    assert {r["split"] for r in recs} == {"train", "val"}
    assert all(r["subset"] == "subset-2" for r in recs if r["split"] == "train")
    assert all(r["subset"] == "subset-1" for r in recs if r["split"] == "val")


def test_labels_follow_the_counting_rule(tmp_path):
    p = coco(tmp_path)
    b.plan(args(coco=str(p), out=str(tmp_path / "o")))
    ims = {i["path"]: i for i in b.load_annotations(str(p))}
    n = 0
    for line in open(tmp_path / "o" / "recipe.jsonl"):
        r = json.loads(line)
        win, im = r["win"], ims[r["path"]]
        fr = [b.frac_inside(bx, win) for bx in im["pallets"]]
        assert r["count"] == sum(f >= 0.6 for f in fr)                       # label = pallets mostly inside
        assert not any(0.15 <= f < 0.6 for f in fr)                          # no ambiguous cut pallets
        assert len(r["counted"]) == r["count"]
        if r["kind"] != "positive":
            assert r["count"] == 0
        assert 0 <= win[0] < win[2] <= 1280 and 0 <= win[1] < win[3] <= 720  # window inside the image
        n += 1
    assert n > 10


def test_plan_is_deterministic(tmp_path):
    p = coco(tmp_path)
    b.plan(args(coco=str(p), out=str(tmp_path / "a")))
    b.plan(args(coco=str(p), out=str(tmp_path / "b")))
    assert (tmp_path / "a" / "recipe.jsonl").read_bytes() == (tmp_path / "b" / "recipe.jsonl").read_bytes()


def test_render_writes_crops_and_labels(tmp_path):
    p = coco(tmp_path)
    b.plan(args(coco=str(p), out=str(tmp_path / "o")))
    root = tmp_path / "ds" / "dataset"
    for line in open(tmp_path / "o" / "recipe.jsonl"):
        r = json.loads(line)
        f = root / r["path"].lstrip("/").split("/", 1)[1]
        f.parent.mkdir(parents=True, exist_ok=True)
        if not f.exists():
            Image.new("RGB", (1280, 720), (120, 120, 120)).save(f)
    ra = Namespace(recipe=str(tmp_path / "o" / "recipe.jsonl"), dataset_root=str(root), out=str(tmp_path / "o"),
                   splits=["train", "val"], out_long=640, max_upscale=2.0, no_parquet=True, seed=1)
    b.render(ra)
    rows = [json.loads(l) for l in open(tmp_path / "o" / "train.jsonl")]
    assert rows and all(json.loads(x["output"])["pallet_count"] >= 0 for x in rows)
    assert all(max(Image.open(tmp_path / "o" / x["image"]).size) <= 640 for x in rows)
    assert (tmp_path / "o" / "dataset_card.md").exists()
