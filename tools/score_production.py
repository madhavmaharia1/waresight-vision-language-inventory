#!/usr/bin/env python3
"""Score a production replay against hand-checked ground truth.

    python -m tools.score_production
    python -m tools.score_production --replay results/prod_replay.json --truth dataset/generated/production/truth.json

truth.json format (per camera name, per slot index 1..4):

    {"normal1_1": {"1": {"occupied": true,  "load_state": "loaded"},
                   "2": {"occupied": false, "load_state": null}}}

Only the slots present in truth.json are scored. A `_model_said` key, if present, is ignored, which lets
you start from a pre-filled copy and correct only the entries that are wrong.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def verdict(expected: dict, got: dict) -> tuple[bool, bool]:
    """-> (occupancy correct, load state correct). Occupancy is the deployed question."""
    want_occ = bool(expected.get("occupied"))
    got_occ = got["status"] == "occupied"
    occ_ok = want_occ == got_occ
    if not want_occ:
        return occ_ok, occ_ok
    return occ_ok, expected.get("load_state") == got["load_state"]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--replay", default="results/prod_replay.json")
    ap.add_argument("--truth", default="dataset/generated/production/truth.json")
    ap.add_argument("--json", dest="json_out")
    a = ap.parse_args(argv)

    replay = {Path(r["image"]).stem: r for r in json.loads(Path(a.replay).read_text())["results"]}
    truth = json.loads(Path(a.truth).read_text())

    occ_ok = occ_total = 0
    load_ok = load_total = 0
    dmg_tp = dmg_fn = dmg_fp = dmg_tn = dmg_present = 0
    confusion: Counter = Counter()
    rows = []

    for name, slots in sorted(truth.items()):
        cam = replay.get(name)
        if not cam:
            continue
        seen = {s["slot_id"].rsplit("-", 1)[1]: s for s in cam["slots"]}
        for idx, expected in sorted(slots.items()):
            got = seen.get(str(idx))
            if got is None:
                continue
            o_ok, l_ok = verdict(expected, got)
            occ_ok += o_ok
            occ_total += 1
            want = "occupied" if expected.get("occupied") else "empty"
            if expected.get("occupied"):
                load_total += 1
                load_ok += l_ok
            confusion[(want, got["status"])] += 1
            if "damage" in expected and expected.get("occupied"):
                want_d = set(expected.get("damage") or [])
                got_d = set(got.get("damage") or [])
                dmg_present += 1
                if want_d and got_d:
                    dmg_tp += 1
                elif want_d and not got_d:
                    dmg_fn += 1
                elif not want_d and got_d:
                    dmg_fp += 1
                else:
                    dmg_tn += 1
            if not o_ok or (expected.get("occupied") and not l_ok):
                rows.append({
                    "camera": name, "slot": idx,
                    "expected": f"{want}/{expected.get('load_state') or '-'}",
                    "got": f"{got['status']}/{got['load_state'] or '-'}",
                    "occupancy_ok": o_ok, "load_ok": l_ok if expected.get("occupied") else None,
                })

    if not occ_total:
        print("No overlapping entries between the replay and truth.json.")
        return 2

    print(f"Slots scored:            {occ_total}")
    print(f"Occupancy correct:       {occ_ok}/{occ_total} = {occ_ok / occ_total:.1%}")
    if load_total:
        print(f"Load state correct:      {load_ok}/{load_total} = {load_ok / load_total:.1%}  (occupied slots only)")
    if dmg_present:
        print(f"Damage correct:          {dmg_tp + dmg_tn}/{dmg_present} "
              f"(missed {dmg_fn}, false alarms {dmg_fp})")
    print("Confusion (truth -> predicted):")
    for (want, got), n in sorted(confusion.items()):
        print(f"  {want:9s} -> {got:9s}  {n}")

    errors = [r for r in rows]
    if errors:
        print(f"\nMismatches ({len(errors)}):")
        for r in errors:
            print(f"  {r['camera']:24s} slot {r['slot']}  expected {r['expected']:20s} got {r['got']}")

    summary = {
        "slots": occ_total,
        "occupancy_correct": occ_ok,
        "occupancy_accuracy": round(occ_ok / occ_total, 4),
        "load_state_correct": load_ok,
        "load_state_accuracy": round(load_ok / load_total, 4) if load_total else None,
        "damage": {"scored": dmg_present, "detected": dmg_tp, "missed": dmg_fn,
                   "false_alarms": dmg_fp, "clean_correct": dmg_tn},
        "confusion": {f"{w}->{g}": n for (w, g), n in confusion.items()},
        "mismatches": errors,
    }
    if a.json_out:
        Path(a.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.json_out).write_text(json.dumps(summary, indent=1))
        print(f"\nwrote {a.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
