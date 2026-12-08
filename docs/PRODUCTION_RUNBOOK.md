# Running WareSight in production mode

Everything is driven from `dataset/generated/production/`. That folder is the warehouse: each image is a
camera POV, each camera sees a 2x2 rack, and each of the four quadrants is one slot.

---

## 1. Start the backend

Two terminals are needed. First the API:

```bash
cd /home/talha/Documents/ICT304/waresight_project

# one-time (or after changing the image set): build zones, cameras, slots and the SKU master
.venv/bin/python -m tools.provision_production --db /tmp/ws_prod2/prod.db

# start the API
WARESIGHT_DB=/tmp/ws_prod2/prod.db \
WARESIGHT_MEDIA_DIR=/tmp/ws_prod2/media \
WARESIGHT_AUTH=off \
WARESIGHT_MOCK=0 \
WARESIGHT_AUTO_SEED=0 \
.venv/bin/uvicorn waresight.api.main:app --host 127.0.0.1 --port 8020
```

`WARESIGHT_MOCK=0` is the important one: with the default `1`, uploads are read by the offline simulator
instead of your model. Check it worked:

```bash
curl -s http://127.0.0.1:8020/api/v1/health
# {"status":"ok", ..., "mock_mode":false}
```

The model endpoint and model id come from `.env` (`WARESIGHT_BASE_URL`, `WARESIGHT_MODEL`). Verify with:

```bash
.venv/bin/python -m waresight.cli check
```

## 2. Start the frontend

```bash
cd frontend
API_ORIGIN=http://127.0.0.1:8020 yarn dev
```

Open <http://localhost:5173>. `API_ORIGIN` must point at the port from step 1, otherwise the UI talks to a
server that isn't running and every panel shows an error.

---

## 3. What you should see

`zone-A` has 12 cameras / 48 slots, `zone-B` 8 / 32, `zone-C` 8 / 32. After a full replay the ledger
already holds the run:

* **Overview** — occupied vs empty counts, wrong-location and review tiles lit up.
* **Zones** — three cards; open one to see the rack grid per camera.
* **Slots** — filter `flag=wrong_location` to see the four `normal2` slots.
* **Review queue** — the four `normal4` unknown-SKU items, each with its crop, the reading, and the reason
  `SKU SKU-9919 not in SKU master`.
* **Events** — `WRONG_LOCATION` on `normal2_*-3`, `DAMAGE_FLAGGED` on the two damaged racks, `BASELINE` for
  everything else.

## 4. Ingesting a frame by hand (the live demo)

This is the flow to show: the warehouse software crops, the model reads, the tracker decides.

1. Go to **Ingest**.
2. Pick a camera from the dropdown (e.g. `cam-A1-normal1_1`).
3. Choose an image file from `dataset/generated/production/`.
4. Press **Upload and process**.
5. Watch the job progress bar and the four per-slot outcomes.

**Upload the same file twice.** The tracker only commits after `commit_streak` agreeing readings, so the
first upload shows `pending` and the second commits. This is deliberate anti-flicker behaviour, not a bug —
it is worth explaining on camera.

To force a change, upload a picture whose slot differs from the ledger (for example upload
`unloadedpallet_1.jpg` to a camera that currently shows four loaded pallets). The second upload will emit
`LOAD_STATE_CHANGED` or `PALLET_REMOVED`.

## 5. The two deliberate faults to demonstrate

| Fault | Where | What to show |
|---|---|---|
| Misplacement | `normal2` slot 3 — label says `SKU-3003`, slot expects `SKU-1002` | Slots page with the wrong-location flag, the slot drawer, and the `WRONG_LOCATION` event. |
| Unknown product | `normal4` slot 4 — label says `SKU-9919` | Review queue: the item is held with its reason, and the slot stays `unknown` instead of entering the ledger. |

## 6. Assistant

**Assistant** talks to the same database through read-only tools. Ask "where is SKU-1001", "what is in the
review queue", "which slots are wrong location". Actions that would change the ledger (L1/L2) come back as
an approval request rather than executing.

---

## Things that will confuse you if nobody warns you

| Symptom | Cause |
|---|---|
| Every panel errors | Frontend `API_ORIGIN` doesn't match the API port. |
| Uploads succeed but nothing changes | `WARESIGHT_MOCK=1`, or only one upload (commit streak). |
| Slots show `unknown` | The camera has never been ingested, or the reading was held for review. |
| `mock_mode:true` in `/health` | `.env` or the shell still has `WARESIGHT_MOCK=1`. |
| A labelled pallet lands in review | Its SKU isn't in the master (by design for `SKU-9919`). |
| Model reads fail with connection errors | `llama-server` on the GPU box is down; run `python -m waresight.cli check`. |

## Resetting the warehouse

```bash
# re-provision from the plan: wipes zones/cameras/slots and all readings
.venv/bin/python -m tools.provision_production --db /tmp/ws_prod2/prod.db

# or re-run the full 28-image replay from scratch
python -m tools.replay_production --images dataset/generated/production --repeat 2 \
  --api http://127.0.0.1:8020/api/v1 --out results/prod_replay.json
```
