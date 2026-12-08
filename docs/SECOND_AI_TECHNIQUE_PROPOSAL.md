# Second AI technique: EmbeddingGemma 2 multimodal retrieval

**Status: proposal for confirmation, then implementation.**

Companion: `SECOND_TECHNIQUE_RAG_DETAIL.md` (implementation plan).

---

## 0. What changed

I checked the model card for `google/embeddinggemma-2`, and it is a materially better fit than I assumed
from the name alone. It is **not** a text-only encoder:

| Property | Value |
|---|---|
| Modalities | **text, images, video, audio** — one shared vector space |
| Size | 740 M total (270 M text backbone, 170 M vision, 300 M audio), encoders **selectively loadable** |
| Output | 768-d, Matryoshka-truncatable to 512 / 256 / 128 with near-lossless quality to 256 |
| Context | 8,192 tokens; image ≈ 280 tokens |
| Instruction prefixes | task-specific (`SearchQuery` / `Document` / `Classification` …) |
| Licence | Apache 2.0 |
| Runs | consumer hardware, CPU-capable |
| Preprocessing note | must run in **bf16 or fp32**, never fp16 (NaN) |

Because it embeds **images**, the second technique can do something the VLM cannot: compare a *future
frame* against *what that slot looked like before*. That is a real perception capability, not just text
search — and it belongs to a different sub-system from the reader.

Runtime check on this machine: `torch==2.15.0+cpu` and `sentence-transformers` install cleanly on Python
3.14. Text-only use needs **270 M parameters**, i.e. a few hundred MB in memory at fp32 — no GPU
contention with the 12B reader, which is the constraint that ruled out YOLO.

---

## 1. Two jobs for one model

### Job A — semantic retrieval for the assistant *(text)*

The assistant has six SQL tools and fails predictably: it must guess which tool with which arguments, and
anything not in the database (a client SOP, a damage procedure, a put-away rule) is unanswerable.

Index the warehouse's own text — typed events, review reasons, SKU master, uploaded SOPs — and retrieve
the top-k before answering.

| Question | Today | With retrieval |
|---|---|---|
| "what happened in aisle C yesterday afternoon?" | no time filter in any tool; model guesses | retrieves the actual events |
| "what should I do with a crushed pallet?" | **not in the database at all** | retrieves the client's SOP |
| "which SKUs are overstocked?" | model invents an answer | retrieves nothing relevant and *says so* |

### Job B — visual drift detection per slot *(image)*

This is the part that makes the choice defensible rather than convenient.

Every slot already stores a crop per observation. Embed the **reference crop** (the committed state) once,
then embed each **new crop** and compare:

```
similarity(new_crop, committed_crop)
        ├─ high   → nothing changed; the VLM read is redundant, skip it      (speed)
        └─ low    → something changed; send the crop to the VLM and tracker  (trigger)
plus
        ├─ similarity to "empty slot" reference set  → empty
        └─ similarity to "loaded pallet" reference set → occupied
```

Why this is valuable, concretely:

1. **It attacks our measured failure.** The fine-tune still calls **44 of 132 empty crops occupied**.
   An image-embedding nearest-neighbour vote over reference crops is a genuinely different decision
   boundary.
2. **It answers "did anything change?" without invoking a 12B model.** For a 60-slot warehouse that mostly
   does not change, this is the difference between sweeping every slot every minute and only reading the
   2–3 that moved. Reported honestly: it is an *approximate* trigger, and a fixed camera makes it reliable
   because the framing does not move.
3. **It uses the model as designed.** EmbeddingGemma is built for exactly this: MIEB and MMEB image tasks
   are in its benchmarks.

The VLM stays the only thing that can read a label, describe damage, or produce a structured reading. The
embedding model decides **which crops are worth reading**, and which look empty.

---

## 2. Why not the alternatives

| Option | Why not |
|---|---|
| **YOLO / detector** | ~2 GB, needs a training run, competes for the single 16 GB card and forces a smaller `-np` on the model that matters. Highest risk for the remaining time. |
| **Classical CV features** | Cheap and effective for occupancy, but hard to defend as "a second AI technique" to a marker, and it does nothing for the assistant. |
| **EmbeddingGemma 2 (chosen)** | 740 M, CPU, Apache 2.0, serves *two* sub-systems, benchmarked on image retrieval, and gives a two-condition experiment for each job. |

The deciding argument: every other option improves one thing. This one adds a **knowledge layer** and a
**change detector** and is still one dependency.

---

## 3. Cost and risk

| Item | Detail |
|---|---|
| Install | `torch==2.15.0+cpu` + `sentence-transformers` (verified installable, Python 3.14) |
| Memory | ~0.6 GB (text-only encoder) to ~1.5 GB (text + vision) in fp32, **CPU** |
| GPU | none — the 12B reader is untouched, `-np 8` and MTP keep working |
| Model download | ~1.5 GB from Hugging Face, once |
| Precision trap | must be bf16/fp32; **fp16 silently returns NaN** — this is a real reporting point |
| First-run latency | encoding ~3,000 crops on CPU is minutes, not hours; done in batch, cached to disk |
| Risk | embedding similarity may not separate "empty" from "bare pallet" well → measured in the eval, and if it fails the technique is reported as failing (same stance as A1 §8.2) |

---

## 4. What gets evaluated

Two independent experiments, which is what makes this a proper two-technique investigation.

### Experiment 1 — assistant (text retrieval)

40 questions in four groups: 12 factual (in the database), 10 temporal, 10 policy (in an SOP, not the DB),
8 unanswerable. Conditions: **tools only** vs **tools + retrieval**.
Metrics: retrieval hit-rate@5, answer correctness (blind-scored), refusal rate on unanswerable questions,
median latency.

### Experiment 2 — slot change detection (image retrieval)

The 400-crop LOCO test set plus the production POVs. Conditions: **VLM only** vs **embedding pre-filter +
VLM**. Metrics: occupancy accuracy, false-positive rate on empty regions, share of crops the VLM can skip,
end-to-end sweep time.

## 5. Decision

Confirm **EmbeddingGemma 2** and I will:

1. install the CPU stack and load the text-only encoder first;
2. build the knowledge index and the retrieval tool;
3. build the crop embedding store and the change detector;
4. run both experiments and record the numbers;
5. draft the report with both comparisons.

If the vision encoder turns out not to separate our crops, we keep Job A (text retrieval, low risk) and
report Job B as a negative result — which is still a legitimate second technique.
