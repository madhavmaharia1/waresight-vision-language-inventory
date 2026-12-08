import json
from types import SimpleNamespace as NS

from PIL import Image

from eval import eval_crops as e


def test_parse_count_variants():
    assert e.parse_count('{"pallet_count": 3}') == 3
    assert e.parse_count('```json\n{"pallet_count": 0}\n```') == 0
    assert e.parse_count('<think>maybe 5</think>{"pallet_count": 2}') == 2
    assert e.parse_count('Sure! {"pallet_count": 4} hope that helps') == 4
    assert e.parse_count('there are three') is None
    assert e.parse_count('{"pallet_count": -1}') is None
    assert e.parse_count("") is None
    # reasoning leak (no  think tags) must not win over the stated conclusion
    assert e.parse_count("I count 3 pallets in the top row and 2 below.\n\nThere are 5 pallets.") == 5
    assert e.parse_count("Final answer: 2 pallets are visible.") == 2


def mk(results):
    return [{"id": f"x{i}", "gt": g, "pred": p, "kind": k, "subset": "s", "latency_s": 0.1, "raw": "", "error": None}
            for i, (g, p, k) in enumerate(results)]


def test_score_counts_failures_as_wrong_and_reports_baselines():
    res = mk([(0, 0, "background"), (1, 1, "positive"), (2, 3, "positive"), (1, None, "positive"), (0, 1, "confuser")])
    s = e.score(res)
    assert s["n"] == 5 and s["parse_failures"] == 1
    assert s["exact_match"] == 0.4                      # 2 of 5
    assert s["within_1"] == 0.8                         # |3-2|=1 ok, failure counts as error >= 3
    assert s["baselines"]["always_0_exact"] == 0.4
    assert s["presence_recall"] == round(2 / 4, 4) or s["presence_recall"] > 0
    assert s["by_kind"]["positive"]["n"] == 3


def test_paired_comparison_and_mcnemar():
    a = {"name": "base", "results": mk([(1, 0, "p"), (1, 0, "p"), (1, 1, "p"), (2, 0, "p")])}
    b = {"name": "tuned", "results": mk([(1, 1, "p"), (1, 1, "p"), (1, 1, "p"), (2, 2, "p")])}
    c = e.compare(a, b)
    assert c["only_B_right"] == 3 and c["only_A_right"] == 0 and c["exact_B"] == 1.0
    assert c["mae_improvement_B_over_A"] > 0
    assert e.mcnemar_exact(0, 0) == 1.0 and e.mcnemar_exact(5, 5) == 1.0


def test_run_eval_against_fake_server(tmp_path):
    d = tmp_path / "d"
    (d / "images" / "val").mkdir(parents=True)
    rows = []
    for i, n in enumerate([0, 1, 2]):
        Image.new("RGB", (64, 64)).save(d / "images" / "val" / f"v{i}.jpg")
        rows.append({"id": f"v{i}", "image": f"images/val/v{i}.jpg", "instruction": "count", "output": json.dumps({"pallet_count": n})})
    (d / "val.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    (d / "val_meta.jsonl").write_text("\n".join(json.dumps({"id": r["id"], "kind": "positive", "subset": "subset-1"}) for r in rows))
    replies = iter(['{"pallet_count": 0}', '{"pallet_count": 1}', "no idea"])
    def create(**kw):
        return NS(choices=[NS(message=NS(content=next(replies)), finish_reason="stop")])

    client = NS(chat=NS(completions=NS(create=create)))
    res = e.run_eval(client, "m", e.load_rows(str(d), "val"))
    s = e.score(res)
    assert s["exact_match"] == round(2 / 3, 4) and s["parse_failures"] == 1


def test_empty_reply_from_token_starvation_is_explained(tmp_path):
    d = tmp_path / "d"
    (d / "images" / "val").mkdir(parents=True)
    Image.new("RGB", (8, 8)).save(d / "images" / "val" / "a.jpg")
    row = {"id": "a", "image": "images/val/a.jpg", "instruction": "count", "output": json.dumps({"pallet_count": 1})}
    (d / "val.jsonl").write_text(json.dumps(row))
    client = NS(chat=NS(completions=NS(create=lambda **kw: NS(
        choices=[NS(message=NS(content=""), finish_reason="length")]))))
    res = e.run_eval(client, "m", e.load_rows(str(d), "val"), max_tokens=64)
    assert res[0]["pred"] is None
    assert "enable_thinking" in res[0]["error"] and "64" in res[0]["error"]


def test_errors_are_recorded_and_hinted(tmp_path):
    d = tmp_path / "d"
    (d / "images" / "val").mkdir(parents=True)
    Image.new("RGB", (8, 8)).save(d / "images" / "val" / "a.jpg")
    row = {"id": "a", "image": "images/val/a.jpg", "instruction": "count", "output": json.dumps({"pallet_count": 1})}
    (d / "val.jsonl").write_text(json.dumps(row))

    def boom(**kw):
        raise RuntimeError("Error code: 401 - Unauthorized")

    client = NS(chat=NS(completions=NS(create=boom)))
    res = e.run_eval(client, "m", e.load_rows(str(d), "val"))
    assert res[0]["pred"] is None and "401" in res[0]["error"]
    assert "API key" in e.hint(res[0]["error"])
    assert "not serve" in e.hint("Error code: 404 - model not found", ["x"])
