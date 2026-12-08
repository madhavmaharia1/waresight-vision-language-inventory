import json
from eval.evaluate_loco import count_metrics, load_pallet_counts


def test_metrics():
    m = count_metrics([(1, 1), (2, 3), (4, 2)])
    assert m["n"] == 3 and m["exact_match"] == round(1 / 3, 3) and m["within_1"] == round(2 / 3, 3)
    assert m["mean_signed_error"] == round((0 + 1 - 2) / 3, 3)


def test_loco_loader(tmp_path):
    coco = {"categories": [{"id": 1, "name": "Pallet"}, {"id": 2, "name": "stillage"}],
            "images": [{"id": 10, "file_name": "a.jpg"}, {"id": 11, "file_name": "b.jpg"}],
            "annotations": [{"image_id": 10, "category_id": 1}, {"image_id": 10, "category_id": 1},
                            {"image_id": 11, "category_id": 2}]}
    p = tmp_path / "c.json"; p.write_text(json.dumps(coco))
    assert load_pallet_counts(str(p)) == {"a.jpg": 2}


def test_manifest_selection_and_image_resolution(tmp_path):
    from eval.evaluate_loco import build_index, resolve_image, select_from_manifest
    m = tmp_path / "m.csv"
    m.write_text("image_id,file_name,path,subset,session,camera,width,height,n_pallet,n_small_load_carrier,n_stillage,n_pallet_truck,n_forklift,pallet_bucket,split\n"
                 "1,a.jpg,/dataset/subset-1/a.jpg,subset-1,,,10,10,3,0,0,0,0,2-3,val\n"
                 "2,b.jpg,/dataset/subset-1/b.jpg,subset-1,,,10,10,20,0,0,0,0,9-20,val\n"
                 "3,c.jpg,/dataset/subset-4/c.jpg,subset-4,,,10,10,2,0,0,0,0,2-3,test\n"
                 "4,d,5.jpg,/dataset/subset-1/d,5.jpg,subset-1,,,10,10,1,0,0,0,0,1,val\n".replace("d,5.jpg,/dataset/subset-1/d,5.jpg", '"d,5.jpg","/dataset/subset-1/d,5.jpg"'))
    rows = select_from_manifest(str(m), "val", max_gt=8)
    assert sorted(r["file"] for r in rows) == ["a.jpg", "d,5.jpg"]          # b has too many pallets, c is test
    root = tmp_path / "imgs" / "subset-1"; root.mkdir(parents=True)
    (root / "a.jpg").write_bytes(b"x"); (root / "d.5.jpg").write_bytes(b"x")  # dot variant of the comma name
    idx = build_index(str(tmp_path / "imgs"))
    found = {r["file"]: resolve_image(str(tmp_path / "imgs"), idx, r) for r in rows}
    assert found["a.jpg"].endswith("a.jpg") and found["d,5.jpg"].endswith("d.5.jpg")
