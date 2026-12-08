# Option 1 in detail: EmbeddingGemma retrieval for the assistant

Companion to `SECOND_AI_TECHNIQUE_PROPOSAL.md`. This is what I would build if you pick Option 1.

---

## 1. Why this sub-system, not the reader

The pallet reader already demonstrates one technique (a fine-tuned, schema-constrained VLM). The rubric
wants a *second technique, justified*. Putting it in the assistant means the report can say:

> WareSight uses two AI techniques in two different sub-systems. A 4-bit fine-tuned VLM reads each slot
> crop (perception). An embedding model indexes the warehouse's own text so the assistant can retrieve the
> right records before it answers (knowledge retrieval). They fail in different ways, so they are evaluated
> separately and combined only where it helps.

That is a much stronger story than two models doing the same job.

## 2. What is broken today

The assistant has six SQL tools. Two failure modes are visible in the transcripts:

| User question | Today |
|---|---|
| "which pallets look damaged?" | works, because `recent_events(type=…)` happens to exist |
| "what happened in aisle C yesterday afternoon?" | the model must guess `recent_events` with a time filter the tool does not have |
| "what should I do with a crushed pallet?" | the knowledge exists only as a client SOP, **not in the database at all** |
| "which SKUs are overstocked?" | no such concept in the schema; the model invents an answer |

Retrieval fixes the middle two and makes the last one answerable with "that is not in the system, here is
the closest thing I have".

## 3. Architecture

```
                 ┌──────────────── postgres/sqlite, unchanged ───────────────┐
                 │ events · observations · slot_state · review reasons       │
                 │ SKU master · alert rules · *documents (SOPs, handbook)*   │
                 └───────────────────────────┬──────────────────────────────┘
                                             │ on write / on startup
                                             ▼
                                ┌──────────────────────────┐
                                │ embedder (small model)   │  text → 768-d vector
                                └────────────┬─────────────┘
                                             ▼
                          ┌─────────────────────────────────────┐
                          │ vector index (JSON / sqlite blob)   │  cosine similarity
                          └──────────────────┬──────────────────┘
                                             │ top-k for the question
user question ──────────────────────────────►├──► agent prompt + SQL tools ──► answer
```

Two rules keep it honest:

* **Retrieval never writes.** It only supplies context; all mutations still go through the existing
  approval gate.
* **Retrieved text is untrusted** exactly like label text, and is quoted into the prompt as data.

## 4. Implementation sketch

| Piece | Detail |
|---|---|
| `waresight/knowledge.py` *(new)* | builds "documents" from the DB: one per event, one per SKU, one per review item, plus uploaded SOP files |
| `waresight/embedder.py` *(new)* | calls an OpenAI-compatible `/v1/embeddings` endpoint; falls back to a deterministic hashing embedder when no server is available (so tests and demos work offline) |
| `waresight/retrieval.py` *(new)* | brute-force cosine over a few thousand vectors — fast enough, no FAISS |
| `waresight/agent.py` | one new tool `search_knowledge(query)`, plus top-k snippets injected into the system prompt |
| `waresight/api/routers/knowledge.py` *(new)* | `POST /knowledge/documents` to upload an SOP, `GET /knowledge/search` for debugging |
| Frontend | a small "Knowledge" panel under Settings to upload and preview documents |

Index size: a few thousand events × 768 floats is ~10 MB of JSON, or a `BLOB` in SQLite. Re-embedding only
happens for new events, so the cost is amortised.

## 5. Evaluation

**Question set.** 40 questions written against the production dataset, in four groups:

| Group | n | Example | Correct source |
|---|---|---|---|
| factual (in DB) | 12 | "which slot holds SKU-3003?" | the slot row |
| temporal | 10 | "what changed in aisle C on the 5th?" | the event rows |
| policy (not in DB) | 10 | "how should a crushed pallet be handled?" | the SOP document |
| unanswerable | 8 | "what is the wholesale price of SKU-1001?" | should refuse |

**Conditions.**

1. tools only (today)
2. tools + retrieval

**Metrics.**

| Metric | Why |
|---|---|
| Retrieval hit-rate@5 | did the right document come back (retrieval quality separately from the LLM) |
| Answer correctness (blind-scored 0/1) | end-to-end |
| Refusal rate on unanswerable questions | hallucination control |
| Median latency | retrieval adds a call |

Expected: retrieval is a large gain on policy questions, neutral on factual ones, and *improves* refusal
because the model can see that nothing relevant came back.

## 6. What we need from the model side

The current `llama-server` build reports:

```
POST /v1/embeddings → 501 "This server does not support embeddings.
                            Start it with `--embeddings`"
```

So the server **can** do it, it is just not started with the flag. Two ways forward:

1. **Restart with `--embeddings`** (preferred): the same 12B model can produce sentence embeddings, no new
   download, no Python ML dependency, one HTTP call.
2. **Separate small embedding model** (EmbeddingGemma GGUF, ~300 MB–1 GB) on its own port if the 12B's
   embedding quality is poor or its context is tied up by vision.

I would try (1) first: if the 12B's embeddings separate warehouse questions well, the whole thing costs
one flag and no extra memory.

## 7. Risks

| Risk | Mitigation |
|---|---|
| 12B embeddings are mediocre for retrieval | measure hit-rate first on 20 questions; fall back to EmbeddingGemma GGUF |
| `--embeddings` reduces the slots available for vision | run the embedder in a **separate** llama-server process, or pre-embed in batch |
| Index goes stale | re-embed on `event.created` via the existing SSE hub |
| Retrieved context pushes the prompt over budget | cap to top-5 snippets, 300 chars each |
