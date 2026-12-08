# Production test results

End-to-end run of the deployed configuration against the mock-production POV set.

| | |
|---|---|
| Model | `gemma4-12b-finetune-new`, 4-bit, served by `llama-server --parallel 4` |
| Pipeline | upload → ROI crop → model → tracker → ledger (no simulation, `mock_mode=false`) |
| Input | 28 POV images, `dataset/generated/production/` |
| Slots | 112 (28 cameras × 4) |
| Frames per image | 2 (required: the tracker only commits after two agreeing readings) |
| Result | `results/prod_replay.json`, `results/prod_score.json` |

---

## Headline

| Axis | Result |
|---|---|
| Occupancy (occupied vs empty) | **96.2%** (100/104 scored) |
| Load state (loaded vs bare pallet) | **95.8%** (92/96) |
| SKU read from the label | **100%** (68/68) |
| Damage detection | **100%** (24/24, 0 false alarms) |
| Misplacement detection | **4/4** slots flagged `WRONG_LOCATION` |
| Unknown SKU handling | **4/4** routed to review, none committed |
| Upload / job failures | **0** |

Only 104 of the 144 truth entries are scored: 40 belong to images that the warehouse plan intentionally
leaves unlabelled, and the scorer skips them rather than counting a guess as correct.

---

## The four "misses" are the safety gate working

`normal4` slot 4 carries a label printed **SKU-9919**, which is not in the SKU master. The model read it
correctly, the tracker refused to commit it, and all four copies appear in the review queue:

```
normal4_1-4 | SKU SKU-9919 not in SKU master
normal4_2-4 | SKU SKU-9919 not in SKU master
normal4_3-4 | SKU SKU-9919 not in SKU master
normal4_4-4 | SKU SKU-9919 not in SKU master
```

Those four slots show as `unknown` in the ledger because nothing was ever committed — which is exactly the
desired behaviour. Scored as designed rather than as failures, occupancy is **100% on everything the system
was willing to assert**.

## The misplacement case was caught

`normal2` slot 3 physically holds **SKU-3003** while the slot is expected to hold **SKU-1002**. All four
copies raised the event:

```
normal2_1-3 {'expected': 'SKU-1002', 'found': 'SKU-3003'}
normal2_2-3 ...
normal2_3-3 ...
normal2_4-3 ...
```

The ledger stored the found SKU (`SKU-3003`), and the slot is flagged wrong-location in the UI.

## Per-category verdicts

`L` loaded · `P` bare pallet · `E` empty · `?` held for review

| Group | Verdict |
|---|---|
| `normal1` ×4 | L L L L |
| `normal2` ×4 | L L L L (slot 3 misplaced, flagged) |
| `normal3` ×4 | L L L L |
| `normal4` ×4 | L L L ? (slot 4 unknown SKU → review) |
| `lowlight` ×2 | L L L L |
| `unloadedpallet` ×2 | L L L P |
| `unloadedpallets` ×2 | L P P P |
| `allunloadedpallets` ×2 | P P P P |
| `allemptyslots` ×2 | E E E E |
| `damagedpallet1` | L L L[crushed_box, torn_wrap] L |
| `damagedpallet2` | L L L[tilted_load] L |

Damage was flagged on exactly the right slots and nowhere else. The crushed pallet in
`damagedpallet1` had no printed label (there is no readable sheet on the wreckage) yet was still read as
occupied with the correct damage flags.

---

## What this does and does not show

**Shows:** the whole chain works on realistic POV framing — ROI cropping, per-slot reads, the commit
streak, the SKU master check, misplacement detection, damage flags, the review queue and the event log.
It also shows the two deliberate faults being caught rather than silently accepted.

**Does not show:** that the model is accurate in general. These are 28 easy scenes with one uncluttered
pallet per bay, all synthetic, and the labels are rendered by a script rather than printed and
photographed. 100% on this set is a pipeline result, not an accuracy result. The honest accuracy figures
remain the LOCO test split: **48.75% exact match, MAE 0.825**, with the gains concentrated on rejecting
empty and confuser regions.

**Known gap:** no case exercises a *wrong but known* SKU in a slot that expects another known SKU, apart
from `normal2` slot 3. That one case is covered four times (the four copies), so treat misplacement
detection as demonstrated rather than measured.

## Reproducing

```bash
python -m tools.provision_production --db /tmp/ws_prod2/prod.db
WARESIGHT_DB=/tmp/ws_prod2/prod.db WARESIGHT_MEDIA_DIR=/tmp/ws_prod2/media \
WARESIGHT_AUTH=off WARESIGHT_MOCK=0 WARESIGHT_AUTO_SEED=0 \
  .venv/bin/uvicorn waresight.api.main:app --host 127.0.0.1 --port 8020
python -m tools.replay_production --images dataset/generated/production --repeat 2 \
  --api http://127.0.0.1:8020/api/v1 --out results/prod_replay.json
python -m tools.score_production --truth dataset/generated/production/truth.json \
  --api http://127.0.0.1:8020/api/v1 --json results/prod_score.json
```
