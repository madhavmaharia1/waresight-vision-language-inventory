# Knowledge retrieval (second AI technique)

The VLM reads the rack. This feature answers questions **about the warehouse's own records and
procedures**, which the six SQL tools cannot reach.

---

## 1. What it does

| Question | Before | After |
|---|---|---|
| "what should I do with a crushed pallet?" | not in the database — the model guessed | answered from the uploaded handbook |
| "which pallet is in the wrong slot?" | depends on the model picking the right tool argument | the event is retrieved and quoted |
| "how many tiers may I stack?" | invented an answer | answered from the SOP |

The assistant gains one read-only tool, `search_knowledge`, **and** receives retrieved context before it
chooses any tool. Both paths matter: the context fixes questions whose answer exists but whose shape no
tool argument matches; the tool handles follow-up questions mid-conversation.

---

## 2. How it works

```
warehouse database ──► documents ──► EmbeddingGemma 2 (text encoder, CPU, fp32) ──► 768-d vectors
knowledge/documents/*.md ─────────────┘                                              │
                                                                                     ▼
                                                                       knowledge/index.json
user question ──► query embedding ──► cosine top-k (min score 0.62) ──► prompt context + tool
```

### Documents

Four kinds, all carrying a title and a short body:

| Kind | Source | One document per |
|---|---|---|
| `event` | `events` table | typed event, e.g. "DAMAGE_FLAGGED on cam-C3-3 … crushed_box, torn_wrap" |
| `sku` | `skus` + `slot_state` | SKU, e.g. "SKU-1001 is Bottled water. Held in slots cam-A1-1." |
| `review` | open review items | why a reading was held |
| `document` | `knowledge/documents/*.md` | **one per markdown section**, not per file |

The last row is the important design decision. A whole handbook as a single document is unretrievable: its
mean embedding matches every question weakly. Splitting on `#` headings gave a **10/10** policy hit-rate
with 9 of 10 at rank 1, against 0/10 when the file was embedded whole.

### The embedder

`google/embeddinggemma-2`, text encoder only (270 M of the 740 M model), run on the **CPU** so the GPU stays
free for the 12B reader.

* **fp32**, never fp16 — the model card warns that fp16 overflows its activation range and returns NaN
  *silently*.
* Retrieval is asymmetric, so queries are prefixed `task: question answering | query: …` and documents
  `title: … | text: …`.
* A deterministic `HashingEmbedder` fallback keeps unit tests and offline demos working without the model.
  It is clearly marked `semantic: false` in the UI and must never be reported as the evaluated system.

### Index

Brute-force cosine over a flat JSON file (`knowledge/index.json`). At 227 documents a query takes
milliseconds; no vector database is warranted. Rebuild is triggered on upload, on delete, or manually from
the UI.

---

## 3. Evaluation

`tools/eval_retrieval.py` with `tools/questions.json`: 40 questions in four groups, two conditions, same
model and temperature.

| Group | n | What it tests |
|---|---|---|
| factual | 12 | answer already in the database (control — retrieval should not hurt) |
| temporal | 10 | questions about the event history |
| policy | 10 | answers that exist **only** in the uploaded handbook |
| unanswerable | 8 | questions the system cannot know; must refuse, not invent |

**Results** (`results/retrieval_eval.json`):

| Condition | Overall | factual | temporal | policy | unanswerable | median latency |
|---|---|---|---|---|---|---|
| tools only | 67.5% (27/40) | 83.3% | 70.0% | **20.0%** | 100% | 1.27 s |
| + retrieval | **92.5% (37/40)** | 91.7% | 80.0% | **100%** | 100% | 1.77 s |

Retrieval hit-rate@6 on the policy questions: **10/10**, nine of them at rank 1.

The accuracy figure is a substring check (`must_contain`), so it is mechanical and reproducible rather than
a judgement call. Costs 0.5 s of median latency for one embedding call.

---

## 4. Using it

```bash
# the index builds itself on first use; or rebuild explicitly
curl -X POST http://127.0.0.1:8020/api/v1/knowledge/rebuild

# inspect what would be retrieved
curl "http://127.0.0.1:8020/api/v1/knowledge/search?q=crushed+pallet"

# add an operator document (markdown or text; one document per heading)
curl -X POST http://127.0.0.1:8020/api/v1/knowledge/documents \
  -F "file=@knowledge/documents/warehouse-handbook.md"
```

In the UI: **Settings → Knowledge**. Shows index size and which embedder is active, lets an admin upload
and delete documents, and has a search box to see the retrieved hits with their scores.

---

## 5. Limits worth stating in the report

* **The handbook is synthetic.** It was written by the team to demonstrate the capability; a real client
  supplies their own SOPs.
* **Substring scoring** measures whether the answer contains the expected fact, not whether it reads well.
* **Retrieval does not verify truth.** If a document is wrong, the assistant will confidently repeat it.
* **No incremental update.** The index is rebuilt wholesale; at a few hundred documents that is cheap, but
  an event stream would need per-write upserts at scale.
* **Image retrieval was evaluated and rejected** — see the report's technique comparison: 2.3 s per crop on
  CPU, and empty/bare-pallet similarity overlapped too much to be a reliable classifier.
