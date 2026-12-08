# WareSight

An AI warehouse inventory system that reads pallet labels from fixed camera feeds and keeps a live ledger
of what is stored where.

A vision-language model (Gemma 4 12B, fine-tuned and QAT-quantised) reads each rack slot from a camera
frame. A reconciliation layer decides when a reading is trustworthy enough to commit, and a
retrieval-augmented assistant answers questions about inventory, history and operating procedure.

**Stack:** FastAPI + SQLite backend, SvelteKit console (plain CSS, dark only), llama.cpp model server.
Python 3.14 (developed and tested on it; 3.10+ should work).

VLM: Qwen3.5 9B NVFP; 262,144 context window (Quantised to FP8 from F16); 8 concurrency: Link to base model [https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-unquantized](https://huggingface.co/google/gemma-4-12B-it-qat-q4_0-unquantized)
Hardware: 5060 Ti 16GB
Inferene Engine: LLama.cpp

Note: The model may not be available 24/7 post submission or at the time of marking, as the GPU that is used for hosting it may be busy during continued internal testing for the final project i.e. inference or fine-tuning. Kindly email me at 35418463@student.murdoch.edu.au should you require access to the VLM in case the server is busy. a temporary cloudflare tunnel link will be provided which can be replaced in place of the project's base url.

It is our conscious decision to choose the most capable model for it's size and hardware, and hosting it fully locally to provide the client a complete specialised package at their warehouses without incurring API costs, and the limitations of proprietary models (i.e. not being able to fine-tune them to this specific task, or rate-limits).

---

## 1. What it does

| Capability | How |
|---|---|
| **Slot reading** | Each camera frame is cut into fixed per-slot crops and sent to the VLM, one image per slot. The model returns a schema-validated JSON reading: occupancy, loaded vs bare pallet, SKU, label text, damage flags, confidence. |
| **Reconciliation** | A reading is only committed after it repeats (`commit_streak`, default 2). Low confidence, impossible counts, over-capacity slots and unknown SKUs are held in the review queue instead of being written to the ledger. |
| **Event ledger** | Committed changes emit typed events (`PALLET_PLACED`, `SKU_CHANGED`, `DAMAGE_FLAGGED`, `WRONG_LOCATION`, `NEEDS_REVIEW`, …) with a severity and timestamp. |
| **Review queue** | One item per (slot, reason). Repeated sightings of the same problem bump a sighting count rather than creating duplicates. |
| **Assistant (RAG)** | A tool-calling agent answers from the database (exact SQL tools) *and* from an EmbeddingGemma 2 retrieval index over events, SKU records and operator documents. Retrieval is shown in the UI, so you can see when the knowledge base contributed. |
| **Live console** | SSE-driven updates across slots, events, review, jobs and alerts. Slot drawer with the camera view, ROI overlay, crop, history and manual override. |

### Layout

| Path | Role |
|---|---|
| `waresight/pallet_reader.py` | Image → vision model → schema-validated reading |
| `waresight/schemas.py` | Pydantic schema: decoding constraint and validation gate |
| `waresight/pipeline.py` | Frame → ROI crops → parallel reads → tracker |
| `waresight/tracker.py` | Review gate, debounce, commit, event generation |
| `waresight/db.py` | SQLite schema and queries (shared by API and agent) |
| `waresight/agent.py` | Chat agent: tool loop + retrieval context |
| `waresight/embedder.py` | EmbeddingGemma 2 wrapper (CPU, fp32) with test fallback |
| `waresight/knowledge.py` | Chunking and vector index over DB records + documents |
| `waresight/config.py` | Config loading: env > `.env` > `config.yaml` > defaults |
| `waresight/api/` | FastAPI application (routers, auth, SSE, serializers) |
| `frontend/` | SvelteKit console |
| `eval/`, `data_prep/`, `tools/` | Evaluation, dataset construction, production replay and figures |
| `docs/` | Report, dataset/training notes, evaluation results, configuration, runbook |
| `tests/` | 94 pytest tests; no GPU or network needed |

---

## 2. Prerequisites

- Python 3.10+ (3.14 tested)
- Node.js 20+ and Yarn
- A llama.cpp `llama-server` build with multimodal support **and** MTP/speculative decoding (for the command in §3)
- The fine-tuned GGUF and its vision projector (paths below match this machine)

Everything AI-related is optional at a pinch: `WARESIGHT_MOCK=1` runs the whole app on a simulator, and
knowledge retrieval falls back to a non-semantic embedder if torch cannot load.

---

## 3. Start the model server

This is the exact command used for the production runs. Start it **before** the API.

```bash
./llama-server \
  -m /home/talha/.unsloth/studio/exports/qat-checkpoint-60-GGUF/gemma-4-12B-it-qat-q4_0-unquantized.Q4_K_M.gguf \
  --mmproj /home/talha/.unsloth/studio/exports/qat-checkpoint-60-GGUF/gemma-4-12B-it-qat-q4_0-unquantized.BF16-mmproj.gguf \
  --host 0.0.0.0 --port 8080 \
  -a "gemma4-12b-finetune-new" \
  -np 8 \
  --kv-unified \
  --model-draft ~/Downloads/mtp-gemma-4-12B-it-Q8_0.gguf \
  --spec-type draft-mtp --spec-draft-n-max 3 \
  -fa on \
  -c 131072
```

**Why each flag matters:**

| Flag | Reason |
|---|---|
| `-m` / `--mmproj` | The Q4_K_M text weights and the BF16 vision projector. Both are required; without `--mmproj` the server has no vision. |
| `-a "gemma4-12b-finetune-new"` | The served model name. It must match `model:` in `config.yaml`, or every request 404s. |
| `-np 8` | Eight parallel slots. Must be **≥** `parallel_reads` in `config.yaml` (also 8), or reads queue up behind each other. |
| `--kv-unified` | One KV buffer shared across all sequences instead of a per-slot partition of `-c`. This is what lets a single read use a long prompt while eight slots run. Only auto-enabled when `-np` is auto, so it is explicit here. |
| `-c 131072` | Total context. With `--kv-unified` this is one shared budget rather than `-c / -np` per slot. |
| `--model-draft` + `--spec-type draft-mtp` + `--spec-draft-n-max 3` | Multi-token prediction. Draft the next 3 tokens, verify in one pass. Faster decoding, identical output sampling. |
| `-fa on` | Flash attention. Needed for usable speed at this context length. |

Check it came up:

```bash
curl -s http://127.0.0.1:8080/v1/models
```

> **If you have no MTP draft model**, drop `--model-draft`, `--spec-type` and `--spec-draft-n-max`. Everything
> else works; throughput is lower.

---

## 4. Install the project

```bash
python -m venv .venv && source .venv/bin/activate

# torch/vision wheels are CPU-only here and larger; the extra index keeps them small
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
```

> **Use `.venv`, not any other environment.** The embedding model installs into it. If you start the API
> from a different interpreter, retrieval silently falls back to a hashing embedder with no semantics.

Copy the example environment file and edit the paths:

```bash
cp .env.example .env      # then edit the paths for your machine
```

---

## 5. Configure

Precedence, highest first: **shell environment → `.env` → `config.yaml` → built-in defaults.**

**`config.yaml`** holds *what the model is and how it samples* — endpoints, model names, temperature,
parallelism, image size. Vision runs at `temperature: 0.0` (deterministic reading); the agent runs at `1.0`.
See `docs/CONFIGURATION.md` for the full reference.

**`.env`** holds *machine state only*:

```bash
WARESIGHT_DB=waresight.db            # SQLite path
WARESIGHT_MEDIA_DIR=media            # frames and crops
WARESIGHT_MOCK=0                     # 1 = offline simulator, no model needed
WARESIGHT_AUTH=off                   # off = no login; local = users and sessions
```

If your llama-server is not on `192.168.1.134`, either edit `defaults.base_url` in `config.yaml` or export:

```bash
export WARESIGHT_BASE_URL=http://127.0.0.1:8080/v1
```

**Verify the whole environment before running anything else** — it reports the interpreter, packages, model
server reachability, embedding model and index state:

```bash
.venv/bin/python -m tools.check_env
```

Expect `Ready.` at the end. Any `FAIL` line prints the fix.

---

## 6. Run the application

Three processes. Start them in this order.

### 6.1 Model server
See §3. Listens on `:8080`.

### 6.2 API (FastAPI)

```bash
source .venv/bin/activate
uvicorn waresight.api.main:app --host 127.0.0.1 --port 8020
```

- `--reload` is fine for development, but drop it for measurement runs (reload restarts the process and
  empties the in-process knowledge index).
- The database is migrated on startup. With an empty file it is seeded with demo cameras and slots; use
  `tools/provision_production.py` instead if you want the 28-camera production layout (see §7).
- Health check: `curl -s http://127.0.0.1:8020/api/v1/health`

### 6.3 Console (SvelteKit)

```bash
cd frontend
yarn install
API_ORIGIN=http://127.0.0.1:8020 yarn dev
```

Open <http://localhost:5173>. **`API_ORIGIN` is mandatory** — the console proxies `/api/v1/*` to it, and
defaults to `:8000`, so leaving it unset makes every panel show a connection error.

For a production build: `API_ORIGIN=http://127.0.0.1:8020 yarn build && node build`.

### Without any model

```bash
WARESIGHT_MOCK=1 uvicorn waresight.api.main:app --port 8020
```

Frame uploads return simulated readings. Useful for UI work only — **mock numbers are not results.**

### With login

`WARESIGHT_AUTH=local` enables users, sessions and CSRF. Seeded accounts: `talha` (admin), `reviewer1`
(reviewer), `viewer1` (viewer), password `waresight` (override with `WARESIGHT_DEFAULT_PASSWORD`).

---

## 7. First run: get data in

The console is empty until a warehouse exists and frames have been read.

```bash
# 28 cameras, 112 slots, 3 zones — built from dataset/generated/production/
.venv/bin/python -m tools.provision_production

# read every frame twice (commit_streak = 2, so one pass leaves slots pending)
.venv/bin/python -m tools.replay_production \
    --api http://127.0.0.1:8020/api/v1 \
    --images dataset/generated/production --repeat 2 \
    --out results/prod_replay.json

# optional: score against ground truth
.venv/bin/python -m tools.score_production \
    --replay results/prod_replay.json \
    --truth dataset/generated/production/truth.json \
    --json results/prod_score.json
```

Around 6 minutes on the reference machine (224 slot reads). **Upload each frame twice** — the commit streak
means a single pass leaves every slot `pending`.

### Where to look

| Page | Shows |
|---|---|
| **Overview** | Occupancy, events, review pressure, camera health |
| **Zones / Slots** | Every position; click a row for the drawer with camera view, ROI overlay and crop |
| **Review** | Items the system refused to trust; accept, reject or correct |
| **Assistant** | Ask questions; tool calls and retrieved documents are shown inline |
| **Knowledge** | Indexed documents, similarity search, upload operator documents |
| **Ingest** | Upload or drop camera frames manually |
| **Cameras** | Per-camera slots and ROI calibration |
| **Models & eval** | Configured endpoints, model tests, evaluation runs |
| **Events / Inventory / Alerts / Audit** | Ledger, SKU locations, rules, audit trail |

Commands line by line, no UI:

```bash
.venv/bin/python -m waresight.cli check                     # endpoint wiring
.venv/bin/python -m waresight.cli read path/to/pallet.jpg   # one image through the model
.venv/bin/python -m waresight.cli ingest frame.jpg --camera cam-A1 --parallel 8
.venv/bin/python -m waresight.cli status
.venv/bin/python -m waresight.cli chat                      # terminal assistant
```

---

## 8. Tests

```bash
WARESIGHT_EMBED_FALLBACK=1 .venv/bin/python -m pytest -q     # 94 passed
cd frontend && yarn check && yarn build
```

`WARESIGHT_EMBED_FALLBACK=1` swaps the embedding model for a deterministic hashing embedder, so tests need
no GPU, no model server and no downloads.

---

## 9. Evaluation

Recorded results live in `results/`; the provenance for every number in the report.

| Script | Purpose | Output |
|---|---|---|
| `eval/evaluate_loco.py` | Pallet counting on the public LOCO dataset | `results/loco_eval_*.json` |
| `eval/eval_crops.py` | Base vs fine-tuned model on crops, with bootstrap CIs | `results/base_*.json`, `results/tuned_*.json` |
| `tools/replay_production.py` | Full pipeline replay over the production cameras | `results/prod_replay*.json` |
| `tools/score_production.py` | Accuracy against `truth.json` | `results/prod_score*.json` |
| `tools/measure_metrics.py` | Latency and throughput under a given config | `results/metrics/*.json` |
| `tools/eval_retrieval.py` | Assistant with and without retrieval | `results/retrieval_eval*.json` |
| `tools/make_report_figures.py` | Regenerates every report chart from the above | `docs/figures/` |

See `docs/EVALS_README.md` for methodology and `docs/PRODUCTION_RUNBOOK.md` for the full measurement run.

---

## 10. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Every console panel errors | `API_ORIGIN` not set, or pointing at the wrong port. Must match the API's port. |
| `model not found` from the API | `-a` on llama-server ≠ `model:` in `config.yaml`. |
| Reads are slow, one at a time | `-np` is lower than `parallel_reads` in `config.yaml`, so reads queue. Set `-np` ≥ 8. |
| Vision returns garbage or empty content | `--mmproj` missing, or thinking mode eating `max_tokens`. |
| Slots stay `pending` forever | Only one frame was uploaded. The commit streak is 2. |
| Retrieval returns nothing useful | API started from the wrong interpreter — run `python -m tools.check_env`. |
| Embeddings produce NaN | EmbeddingGemma2 must run fp32; the loader enforces this, but do not force fp16. |
| Model server won't start / OOM | `-c 131072` is a large KV budget. Lower it, or accept fewer parallel slots. |

---

## 11. Notes

- `dataset/` is not tracked except `dataset/generated/production/`, which the reported numbers depend on.
- `data_prep/data_out/`, `__pycache__`, local databases and `.venv` are ignored.
- Damage, misplacement and unknown SKUs are reported as findings, not silently corrected; anything
  untrustworthy goes to the review queue.
- More detail: `docs/FINAL_REPORT.md` (report), `docs/CONFIGURATION.md`, `docs/KNOWLEDGE_RETRIEVAL.md`,
  `docs/DATASET_AND_TRAINING.md`, `docs/THEME.md`.
