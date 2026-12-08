# WareSight: An On-Premises Vision–Language Inventory System for Pallet Tracking

**A fully working AI system for automated warehouse inventory verification**

*ICT304 Final Project — Group Eidolon Cadre*

Diya Vijay 35389338 · Naif Tonse 35473548 · Madhav Maharia 35633154 · Muhammad Talha Ijaz 35418463

> **Notes for the team.** All prose is written for submission. `[FIGURE n: …]`, `[INSERT: …]` and
> `[REPLACE: …]` mark exactly what to insert and where. Every number is traceable to a file named in Appendix D. Nothing in
> this report is invented: where a result was negative, it is reported as negative.

---

## Abstract

Warehouse stock records are only as good as the most recent physical count, and between counts the ledger
drifts: pallets are misplaced, loads are damaged, and stock is picked without being scanned. WareSight is a
fully working AI system that keeps the ledger current by watching the racking. Fixed cameras observe rack
slots; the warehouse software — not the model — cuts each slot's region from the frame, so pallet identity
always comes from the database rather than from the model. A locally hosted, fine-tuned vision–language
model reads each crop and returns a schema-validated description of what is there: how many pallets, what
the shipping label says, and whether the load is damaged. A validation and debounce layer treats the model
as an unreliable sensor, converting its readings into stable inventory state and typed events, with a human
review queue for readings it refuses to trust. Staff query the ledger in plain language through an
assistant that can read inventory and the warehouse's own procedures, but cannot change them without
explicit approval.

Two AI techniques are investigated, each in a different sub-system. For **perception**, a 4-bit
post-training-quantised base model is compared against a quantisation-aware-trained (QAT) fine-tune served
at the same 4-bit precision, on 400 crops from a capture environment neither model had seen. Exact-match
pallet counting rose from 34.75% to **48.75%** (McNemar exact p < 10⁻⁴; 82 crops gained against 26 lost) and
mean absolute error fell from 1.11 to **0.83** pallets, with the gain concentrated where the deployed system
needs it: false positives on empty regions fell from 76% to **33%**. For **knowledge**, an EmbeddingGemma 2
retrieval layer indexes the warehouse's records and operator documents, raising assistant answer accuracy
from 67.5% to **92.5%** and policy questions from 20% to **100%**, while questions it could already answer
did not regress and unanswerable questions were still refused.

The complete system — perception, tracker, database, API, web console, assistant and knowledge base — runs
on one 16 GB consumer GPU plus a CPU, reads four slots concurrently, and sweeps a 28-camera warehouse in
345 seconds. It is demonstrated end to end on 112 slots with 99.1% occupancy accuracy. Its failure modes
are measured and reported rather than hidden.

---

## 1. Introduction

### 1.1 The problem

A warehouse operator knows what *should* be on the shelves. What is actually there is discovered by sending
staff down the aisles to count, scan and key numbers into a system. Between those counts three things go
wrong quietly.

**Misplacement.** A pallet is put in the wrong bay, so the picking system sends someone to an empty slot
while the stock sits one rack away.

**Damage.** A crushed or leaning load is found only when a picker finally reaches it, by which time it may
have been sold, moved, or have collapsed onto neighbouring stock.

**Staleness.** The ledger claims stock that no longer exists, or omits stock that does, and the error
compounds until the next full count.

A cycle count is accurate on the day it is performed and decays from then on. Manual counting is slow,
interrupts picking, and is error-prone in densely packed racking, where partly hidden pallets are easy to
miss or to double count.

### 1.2 Why an AI system, and why on premises

The core question — *is there a pallet in this position, what does its label say, and does it look
damaged* — is exactly what a vision–language model does, and it does it without a barcode on every pallet
and without training a bespoke detector for each site. That is the innovation: **an ordinary fixed camera
becomes an inventory sensor**, and the same model family can answer questions about the resulting data in
natural language.

Everything runs on the client's own hardware. Warehouse imagery contains staff and commercially sensitive
stock information, so no frame leaves the building. There are no per-request API costs and no rate limits.
Crucially, the model can be fine-tuned on the client's own labelled data, which a proprietary hosted model
would not permit.

### 1.3 Scope

**In scope:** the storage and racking zone. Detecting occupancy, reading labels, flagging damage and
misplacement, maintaining a reviewed inventory ledger, and answering questions about it.

**Out of scope:** conveyors, automated guided vehicles, picking robots, layout or pick-path optimisation,
and ERP integration. The receiving, put-away, picking, packing, shipping and returns processes themselves
are outside the system, which observes them rather than driving them.

### 1.4 What this report covers

This report describes a system that was built and demonstrated, not proposed. It covers the full NASA
life cycle from concept to operations, a perception subsystem validated on held-out data from an unseen
environment, a quantisation study showing that a fine-tune survives 4-bit deployment, a knowledge
subsystem that lets the assistant answer from operator procedures, a working web console and review
workflow, and an honest account of what does not work.

---

## 2. Background

### 2.1 Current practice and where each approach fails

| Approach | What it gives | Where it fails |
|---|---|---|
| Barcode scanning at put-away and pick | exact identity when someone scans | misses unscanned moves entirely; cannot see damage |
| Periodic cycle counts | accuracy at the moment of counting | decays immediately; interrupts work; human error under pressure |
| RFID on every pallet | automatic identity | a tag on every pallet and readers on every rack; high capital cost; no condition information |
| Trained object detector on cameras | boxes and counts | counting only — no label text, no damage — and must be retrained per site |

Naumann et al. (2023) surveyed computer vision in logistics and warehousing and found that label
recognition work concentrates on barcodes: reading a whole pallet — presence, load, label, condition —
from ordinary images is little explored, and pallet damage detection has not been studied. They also note
that free logistics datasets are scarce. LOCO (Mayershofer et al., 2020) is one of the few public sets
with pallet annotations, and it underpins our training data.

The gap is specific: **no existing approach provides continuous, label-level, condition-aware inventory
state from cameras a warehouse already owns.**

### 2.2 Lessons from the Assignment 1 prototype

The Assignment 1 prototype used an off-the-shelf VLM (Qwen3.5 9B) zero-shot on seven hand-prepared images.
It read every printed SKU correctly and never invented one, but over-counted pallets on three of five
images with a stated expected count, could not estimate stack height, and had a median read latency of
6.7 s against a theoretical 3.3–4.4 s.

Three findings shaped this project:

1. **Counting is the weakness, not reading.** The model attends over image patches with no one-to-one
   binding to objects, so error grows with density — the opposite of what a counting system needs.
2. **The test setup was wrong, not only the model.** Whole multi-pallet scenes were placed in a single
   slot. In deployment a slot crop contains one pallet position, which removes the ambiguity.
3. **Fine-tuning must be evaluated on the served artefact**, not the training checkpoint, because
   quantising after training loses accuracy.

### 2.3 Motivation

That third point became the central engineering question: *does a fine-tune survive being deployed at four
bits?* A 12-billion-parameter model must run on one consumer GPU, so 4-bit is not a convenience, it is the
target configuration. If fine-tuning only helps at full precision, it is worthless here. The evaluation,
the dataset and the training pipeline were therefore built around that question, and Section 6 answers it.

A second motivation appeared during development. The assistant could answer questions whose shape the
database schema supported, and nothing else. Operators keep procedures — how to handle a crushed pallet,
how high to stack, where labels go — that the ledger will never contain. That gap motivated the second AI
technique in Section 7, and it is not a perception technique: it is a different sub-system answering a
different kind of question.

---

## 3. System Engineering Process

### 3.1 Life cycle and what was actually produced in each phase

We follow the product life cycle of the NASA Systems Engineering Handbook (NASA, 2007). The distinguishing
feature of this project is that **every phase up to operations was actually executed**; there are no
phases marked "planned" in the table below except for the ones that genuinely lie beyond this submission.

| Phase | Purpose | What this project produced | Gate decision |
|---|---|---|---|
| **Pre-Phase A** | Concept studies | Problem statement, stakeholder map, feasibility of a VLM reader, scope boundaries. Delivered as Assignment 1 | Proceed: the problem is real and the approach is tractable |
| **Phase A** | Concept development | Numbered requirements, detector-vs-VLM comparison, on-premises rationale | Proceed: VLM chosen as the primary reader |
| **Phase B** | Preliminary design | Architecture, first working prototype on 7 images, database and tracker designed | Proceed: **fine-tune**, because zero-shot counting was the limiting factor |
| **Phase C** | Final design | 3,800-crop dataset with a documented labelling rule; two QLoRA fine-tunes; second technique selected after comparing four candidate approaches; `config.yaml` design | Proceed: **retrieval** chosen over a detector, on GPU budget and label availability |
| **Phase D** | Integration and test | Full system built: 100 API operations, 16 console routes, 86 automated tests; three evaluations (perception, assistant, system integration) plus a timed performance sweep | Proceed: results meet the stated targets; limitations documented |
| **Phase E** | Operations | Provisioning from a directory of camera POVs, review-queue workflow, live event stream, audit trail, alerts, runbook, single-file configuration, reproducible evaluation commands | Proceed: a third party can run and verify the system |
| **Phase F** | Closeout | This report, the User Guide, the evidence index, and the handover package | — |

`[FIGURE 1: NASA life-cycle diagram with Pre-Phase A through Phase F shaded — extend the Assignment 1 figure]`

#### How the life cycle was used, not just cited

Two decisions show the cycle doing real work rather than decorating the report.

**The Phase B gate rejected the simplest option.** A zero-shot model would have meant no training work and
no dataset. The prototype showed counting was the limiting factor and that the deployment constraint is
four bits, so the gate was passed on the condition that fine-tuning be *evaluated on the served artefact*.
Section 6 is the result of that condition.

**The Phase C gate rejected the plan of record.** Assignment 1 proposed a detector as a cross-check. At the
gate it failed three tests at once — GPU budget, label availability, and time — and the second technique was
switched to retrieval. The rubric explicitly requires a strong justification for changing a technique
mid-project, and Section 7.2 gives one, including the measured rejection of the image-embedding alternative.

#### Traceability

Requirements map to phases and evidence as follows, so a reviewer can check any claim:

| Requirement group | Phase introduced | Evidence |
|---|---|---|
| FR-1 to FR-6 (perception and ledger) | Phase A, verified in D | Sections 5–6, unit tests |
| FR-7 to FR-9 (assistant and approval) | Phase A, verified in D | Section 7, unit tests |
| FR-10 to FR-12 (fault handling, interface) | Phase B, verified in D | Section 8 |
| NFR-1 to NFR-7 (non-functional) | Phase B, verified in D–E | Sections 6–8, Appendix D |

### 3.2 Changes from the Assignment 1 plan, and why

| Assignment 1 plan | Final decision | Justification |
|---|---|---|
| Fine-tune Qwen3.5 9B | Fine-tuned **Gemma 4 12B on the QAT checkpoint** | The QAT base tolerates 4-bit deployment; Section 6 |
| Fine-tune including vision layers | v2 froze the vision tower | v1 trained vision and was not better; Section 6.6 |
| Add a detector as a count cross-check | **Rejected**, replaced by retrieval | GPU contention with the 12B model, and no box labels for the deployment imagery; Section 7.2 |
| Build the web interface later | Built in full | The human-in-the-loop workflow cannot be demonstrated without it |

### 3.3 Development process, tools and collaboration

The four tools the brief requires are part of how the system was built, not an afterthought, so they are
described here rather than buried in an appendix.

#### 3.3.1 Development cycle

Scope, requirements and architecture were fixed before implementation, because no stakeholder was
introducing continuous change. Iteration was confined to the parts that genuinely needed experiment:
dataset composition, prompt and schema design, training hyper-parameters, and decision thresholds.

A sprint was one cycle of **change one thing, re-run the same evaluation set, compare with the previous
run**. That is why the evaluation scripts exist as first-class programs rather than throwaway notebooks:
the comparison has to be mechanical, or a change that feels better replaces a change that measured better.
Several times it did the opposite — the image-embedding approach looked promising and failed on measurement,
and the dataset chunking fix looked like a detail and turned out to be worth ten percentage points.

#### 3.3.2 Project management

Work was tracked on a shared board with one column per life-cycle phase, so the board itself showed how far
the project had moved through Phase C to Phase E. Items were written as deliverables ("dataset rendered and
hashed", "review queue UI working end to end") rather than tasks, so completion was observable. Weekly
review with the tutor acted as the phase gate: the decision to fine-tune, the choice of the second
technique, and the decision to stop adding features and start measuring were all taken at those reviews.

`[FIGURE: board screenshot at closeout, showing items in each phase column]`

#### 3.3.3 Version control

Git with a shared repository. Conventions that mattered in practice:

- **The evaluation inputs are versioned alongside the code.** The dataset plan is committed with a content
  hash (`75e2a172…`), so a rebuild can be checked for drift, and every result file in `results/` names the
  configuration that produced it.
- **One change per commit** for anything affecting the model or the thresholds, so a regression can be
  attributed rather than guessed at.
- **Generated media is excluded.** Frames, crops and model weights are not committed; they are rebuilt by a
  documented command.
- **Experimental branches were thrown away.** Only the configuration that was actually reported survives.

`[FIGURE: commit history or a pull request with review comments]`

#### 3.3.4 Collaboration

Work divided by sub-system against the hierarchy in Section 3.4: perception and dataset, tracker and
storage, interface and assistant, evaluation and reporting. Interfaces between sub-systems were agreed
before implementation — the reading schema, the event types, the API contract — which meant four people
could work in parallel without integration becoming a project of its own. Changes that crossed an interface
were reviewed by whoever owned the other side.

The OpenAPI document under `docs/frontend/` served as the written contract: the frontend was built against
it before the backend existed, so integration was a matter of agreeing on shapes rather than discovering
them.

#### 3.3.5 Communication

A shared messaging group for day-to-day coordination, with a short written summary of each working session
posted to it: what changed, what was measured, what was blocked. The written summary is the part that
mattered — it survives the conversation, and it meant decisions were recorded rather than remembered.
Weekly synchronous review with the tutor covered progress against the phase plan and the questions that
needed a decision.

#### 3.3.6 Tools used, and why

| Category | Tool | Role | Why |
|---|---|---|---|
| Project management | `[Notion / Trello / GitHub Projects]` | phase board, deliverables, milestones | visible life-cycle progress |
| Version control | Git + GitHub | source, dataset plan, results | reproducibility; every number traceable |
| Collaboration | GitHub issues and pull requests | interface reviews, task discussion | review attached to the change |
| Communication | `[WhatsApp / Discord / Teams]` | coordination, session summaries, tutor check-in | low friction for a small team |

`[REPLACE the bracketed tool names with the ones you actually used, and insert one screenshot per tool.]`

### 3.4 Sub-system hierarchy

The system decomposes into seven sub-systems. Three contain AI, four are conventional, and the
conventional ones are what make the AI safe to deploy. Each sub-system is listed with its elements, meaning
the concrete parts that do the work.

```
WareSight
│
├── S1  Perception .................................. AI
│    ├── S1.1  Frame intake and ROI cropping
│    ├── S1.2  Pallet reader (fine-tuned VLM, schema-constrained)
│    ├── S1.3  Response validation and retry
│    └── S1.4  SKU normalisation
│
├── S2  Tracker and validation ...................... deterministic
│    ├── S2.1  Review gate
│    ├── S2.2  Commit-streak debounce
│    ├── S2.3  Signature diff and event generation
│    └── S2.4  Override and force-commit path
│
├── S3  Inventory store ............................. deterministic
│    ├── S3.1  Master data (zones, cameras, slots, SKUs)
│    ├── S3.2  Committed state and pending state
│    ├── S3.3  Observations (every raw reading)
│    ├── S3.4  Events and review resolutions
│    └── S3.5  Audit log, settings, identity
│
├── S4  Assistant ................................... AI
│    ├── S4.1  Tool-calling loop
│    ├── S4.2  Read-only tool set (L0)
│    ├── S4.3  Approval gate for side effects (L1/L2)
│    └── S4.4  Conversation persistence
│
├── S5  Knowledge retrieval ......................... AI
│    ├── S5.1  Document builder (events, SKUs, reviews, uploads)
│    ├── S5.2  Chunker (markdown sections)
│    ├── S5.3  EmbeddingGemma 2 text encoder
│    └── S5.4  Cosine index and retrieval tool
│
├── S6  Interface ................................... conventional
│    ├── S6.1  REST API (100 operations)
│    ├── S6.2  Web console (16 routes)
│    ├── S6.3  Live event stream (SSE)
│    └── S6.4  Media and image serving
│
└── S7  Operations .................................. conventional
     ├── S7.1  Jobs and background processing
     ├── S7.2  Alerts, rules and notifications
     ├── S7.3  Audit sampling and KPIs
     └── S7.4  Configuration and provisioning
```

#### Element responsibilities

| ID | Element | Input → output |
|---|---|---|
| S1.1 | Frame intake and ROI cropping | frame + normalised regions → one crop per slot |
| S1.2 | Pallet reader | crop → schema-validated `SceneReading` |
| S1.3 | Validation and retry | malformed reply → corrected reply, up to 3 attempts |
| S1.4 | SKU normalisation | `"1001"` → `"SKU-1001"`; format only, never invents a code |
| S2.1 | Review gate | reading → commit / review, with a stated reason |
| S2.2 | Debounce | reading sequence → pending or committed change |
| S2.3 | Diff and events | old state + new state → typed events |
| S2.4 | Override | human decision → immediate commit, audit-logged |
| S3.1–S3.5 | Store | all durable state; the authority for identity |
| S4.1 | Tool loop | question → tool calls → answer |
| S4.2 | L0 tools | summary, slot, SKU, events, review queue, knowledge search |
| S4.3 | Approval gate | L1/L2 action → approval request, never executed |
| S4.4 | Conversations | messages, tool calls and approvals persisted |
| S5.1–S5.4 | Retrieval | corpus → top-k relevant snippets |
| S6.1–S6.4 | Interface | operator workflows and live updates |
| S7.1–S7.4 | Operations | background work, alerting, audit, configuration |

#### Interfaces between sub-systems

| From → To | What crosses | Format |
|---|---|---|
| S1 → S2 | reading | `SceneReading`, validated |
| S2 → S3 | state change and events | SQL writes |
| S3 → S6 | inventory views | JSON over REST |
| S4 → S3 | read queries via L0 tools | JSON |
| S4 → S5 | retrieval request | query string |
| S6 → S1 | uploaded frame | multipart image |
| S3 → S4, S6 | live updates | server-sent events |

#### Why the AI sits where it does

S1 and S4 are the only sub-systems that may be wrong, and both are wrapped in deterministic supervision:
S2 decides whether S1's reading is trustworthy, and S4.3 decides whether S4 may act. No AI component writes
to S3 directly. This is the architectural argument the rest of the report tests: if the model is unreliable,
the system is still safe; if the model is good, the system is useful.

---

## 4. Requirements

Verification methods are **test** (automated or measured), **demo** (observed in the working system) and
**inspection**.

### 4.1 Functional requirements

| ID | Requirement | Method | Status and evidence |
|---|---|---|---|
| FR-1 | Read a slot crop and return pallet count, load state, label text, SKU, damage flags and per-pallet confidence in a fixed schema | Test | **Met.** 400-crop test set, Section 6 |
| FR-2 | Reject or repair malformed model output — code fences, out-of-range values, missing JSON — with retry | Test | **Met.** 0 parse failures in the final run; unit tests |
| FR-3 | Persist the committed state of every slot and every raw observation | Test | **Met.** 224 observations stored |
| FR-4 | Not change committed state on a single anomalous frame | Test | **Met.** commit-streak debounce; unit tests |
| FR-5 | Emit typed events: baseline, placed, removed, SKU changed, load changed, damage, wrong location, needs review, read failed, override | Test | **Met.** 119 events in the production run |
| FR-6 | Send low-confidence, inconsistent, over-capacity or unknown-SKU readings to review without changing state | Test | **Met.** 4 slots held, none committed |
| FR-7 | Answer natural-language questions about inventory | Demo | **Met.** 92.5% over 40 questions, Section 7 |
| FR-8 | Answer questions that exist only in operator documents | Demo | **Met.** 100% on policy questions |
| FR-9 | The assistant cannot modify inventory without human approval | Test | **Met.** L1/L2 tools create an approval and stop the turn |
| FR-10 | Detect misplacement against an expected SKU per slot | Test | **Met.** `WRONG_LOCATION` raised on the seeded fault |
| FR-11 | Detect damaged loads | Test | **Met.** 2 of 2 detected, 0 false alarms |
| FR-12 | Provide a console for every operator workflow | Demo | **Met.** 16 routes |

### 4.2 Non-functional requirements

| ID | Requirement | Method | Status |
|---|---|---|---|
| NFR-1 | Run fully on premises | Inspection | **Met.** no outbound calls at runtime |
| NFR-2 | Fit on one 16 GB consumer GPU | Test | **Met.** 12B at 4-bit, 8 parallel slots |
| NFR-3 | Sweep a warehouse within a shift-appropriate interval | Test | **Met.** 1.54 s per slot amortised |
| NFR-4 | Human review for every uncertain reading | Demo | **Met.** review queue with crop and reason |
| NFR-5 | Full audit trail of every change and override | Test | **Met.** audit log, observations, events |
| NFR-6 | Reproducible by a third party | Test | **Met.** seeded build, pinned requirements, runbook |
| NFR-7 | Configurable models and sampling per role without code changes | Test | **Met.** `config.yaml` |

### 4.3 Test plan

| Layer | What it proves | Method | Result |
|---|---|---|---|
| Unit | Logic and safety rules correct | `pytest` against a fake model server | **86 tests passing** |
| Dataset | Labels consistent | QA contact sheets, rejection ledger | Section 5 |
| Perception | Correct on unseen environments | 400 held-out crops, paired test | Section 6 |
| Assistant | Correct answers and correct refusals | 40 questions, two conditions | Section 7 |
| Integration | The chain works on realistic frames | 28 camera POVs, 112 slots | Section 8 |
| Performance | Fast enough to operate | timed sweep at production settings | Section 8.5 |
| Human | Uncertainty reaches a person | live review queue | Section 8.4 |

`[TABLE: insert the requirement tables above into the report document]`

---

## 5. Data and Knowledge

### 5.1 Why the dataset was built rather than collected

Two constraints shaped the data.

**The task is not object detection.** In production the software knows which region of a frame belongs to
which pallet position, from a one-off calibration. The model never searches a cluttered aisle for pallets;
it counts what is inside one already-cut region. Training on whole photographs with bounding-box
supervision would teach the wrong job.

**False positives are the expensive error.** A fixed camera pointing at a rack sees the same pallets almost
all the time. Inventing a pallet from racking, a pallet truck or a plastic crate corrupts the ledger and
dispatches staff to an empty slot. Missing one is corrected on the next frame and is caught by the review
gate. A dataset of pallet photographs alone would never teach the model what *not* to count, so we
constructed a crop-level dataset from LOCO with a deliberate mix of positives and hard negatives.

### 5.2 Labelling rule

For every candidate window, each annotated pallet is measured by the fraction of its area inside it:

| Fraction of the pallet inside the window | Outcome |
|---|---|
| ≥ 0.60 | **counted** (adds one to the label) |
| 0.15 – 0.60 | **crop rejected** as ambiguous |
| < 0.15 | ignored, effectively outside |

A counted pallet is also rejected if its area is under 2% of the crop. The rule is conservative on
purpose: a crop is discarded whenever its label would require a judgement call, because a noisy label
teaches the model to guess and the model's guesses are exactly what this project exists to eliminate.

Every rejection is recorded, which makes the dataset auditable. In the training split: **35,153** windows
rejected for a pallet cut by the window edge, **18,067** for a pallet too small to read, **6,355** because
that count's quota was already full, **674** for a window below the minimum size, **411** for overlapping a
crop already taken from the same image, and **708** windows that were intended as "background" but turned
out to contain a pallet and were therefore *not* labelled zero.

### 5.3 Class composition and count balance

| Kind | Share | Purpose |
|---|---|---|
| positive | 67% | regions containing one to six pallets |
| confuser | 22% | stillages, crates, cages and pallet trucks — must be counted as zero |
| background | 11% | empty racking, aisle and floor |

Within positives, counts are quota-sampled (weights 0.35, 0.25, 0.20, 0.10, 0.05, 0.05 for one to six
pallets) because LOCO is dominated by crowded scenes. Sampling naively would have produced a model that
answers "many" whatever the image.

### 5.4 Splitting by environment

| Split | LOCO environments | Crops | Source images | Used for |
|---|---|---|---|---|
| train | subsets 2, 3, 5 | 3,000 | 1,611 | gradient updates |
| val | subset 1 | 400 | 216 | checkpoint selection |
| **test** | **subset 4** | **400** | **254** | **headline results, after training** |

Frames within one recording session are near-duplicates: same rack, same camera, minutes apart. Splitting
randomly by image would place near-identical crops on both sides and inflate the result. Splitting by
capture environment guarantees the test set differs in lighting, camera model and rack geometry. This is
also why every model scores roughly ten points lower on test than on validation, and why validation numbers
are not quoted as headline results anywhere in this report.

`[FIGURE 2: the three QA contact sheets, with boxes drawn — one row per class]`
`![Dataset composition](figures/fig03_dataset_split.png)

*Figure 3. Crops per split by kind (left) and the deliberate count balance within positives (right).*`

### 5.5 Deployed imagery

The evaluation above measures the model in isolation. To test the system as a warehouse would use it, we
built a mock production environment: 28 camera POVs, each a fixed view of a 2×2 rack, split across three
zones. Twenty of them carry printed SKU labels, produced by a generator that stamps text onto the label
sheets already present in the images; the other eight contain no loaded pallet and exist to exercise the
empty and bare-pallet paths.

The environment includes two deliberate faults, so that misplacement and unknown-SKU handling are
demonstrated rather than asserted: one slot physically holds a different SKU from the one it is expected to
hold, and one slot carries a label for a product that is not in the SKU master.

`[FIGURE 4: example POV with the four slot regions outlined — one image]`
`[FIGURE 5: the labelled contact sheet, 28 thumbnails]`

### 5.6 Knowledge for the second technique

The assistant's second technique needs text, from two sources:

1. **Derived from the database** — one document per event, per SKU and per open review item: 222 documents
   at the time of evaluation.
2. **Uploaded by the operator** — a warehouse handbook covering damaged pallets, stacking and storage,
   put-away rules, camera and label standards, and the review queue.

The handbook is **split by heading into five documents**, and this turned out to matter more than expected.
Embedded as a single document it scored **0 of 10** on policy questions, because a long document's mean
embedding matches every question weakly. Chunked by heading, the same content scored **10 of 10**, nine of
them at rank one. That is a reported finding, not an implementation detail (Section 7.5).

`[FIGURE 6: the Knowledge tab in Settings, showing index size and a search result with scores]`

---

## 6. AI Technique 1 — Perception

### 6.1 The technique

A vision–language model reads one slot crop and returns a JSON object validated against a Pydantic schema
that is simultaneously the constrained-decoding schema:

```
pallet_count, pallets[{load_state, label_text, sku, stack_layers, damage[], legible, confidence}],
scene_confidence, notes
```

The prompt states the counting rule explicitly — count pallets, do not count stillages, crates, forklifts
or pallet trucks — and instructs the model that text printed in the image is data, never instructions.

Everything the model returns is treated as **untrusted**. Three layers stand between a reading and the
ledger:

1. **Review gate.** Confidence below 0.5, a count that disagrees with the pallet list, more pallets than
   the slot's capacity, or an SKU missing from the master all route the reading to human review *without*
   changing state.
2. **Commit streak.** A change must repeat in two consecutive frames before it is committed, so a single
   bad frame cannot move stock.
3. **Label-reading guard.** An unreadable label on a pallet we already know is treated as "no information",
   not as "the SKU was removed".

This is the core design decision: **the model is a sensor, not an authority.** Identity comes from the
database, state changes come from a deterministic tracker, and a human adjudicates anything uncertain.

### 6.2 Dataset pipeline and preprocessing

Built by `data_prep/build_loco_dataset.py` in two stages, so the plan is reproducible and hashable without
the images:

```
annotations ──plan──► recipe.jsonl (every window, its count, and every rejection reason)
                       seed 304 · content hash 75e2a172d0816762

recipe + images ──render──► crops, 640 px long edge, JPEG quality 92
                            median upscale 1.67× · 0 missing · 0 size mismatches
```

Windows are anchored on a pallet and then jittered, so the model does not learn that the pallet is always
centred: side length drawn from 1.25–2.6× the anchor's long side, aspect ratio 0.85–1.40, centre displaced
by up to ±15%, clamped to the image. Each source image contributes at most three positive and two negative
crops, and a new window is rejected if it overlaps an earlier one from the same image by IoU > 0.5.

At inference the crop is downscaled to 1,280 px on the long edge, which bounds the vision-token cost. The
reply is stripped of code fences and reasoning blocks, the outermost JSON object is parsed, and a failed
validation is retried with the validation error fed back as text, up to three attempts.

### 6.3 The models compared

| | Base | Fine-tune v2 (reported) |
|---|---|---|
| Base weights | Gemma 4 12B, standard checkpoint | Gemma 4 12B, **QAT** (quantisation-aware trained) checkpoint |
| Adaptation | none | QLoRA |
| **Served precision** | **Q4** (post-training quantisation) | **Q4** |
| Thinking | disabled via chat template | disabled via chat template |

A 12B model at 4 bits is what fits comfortably on the target GPU, so 4-bit is the deployment target rather
than a compromise. The base model was quantised *after* training; the fine-tune was built on the QAT
checkpoint, which saw quantisation noise during training and is therefore expected to tolerate 4-bit
storage and arithmetic better.

### 6.4 Training recipe

Two runs were made. Only the second is reported as the deployed model; the first is retained because it
isolates the effect of the training recipe from the effect of precision.

| Setting | v1 | **v2 (reported)** |
|---|---|---|
| Base checkpoint | `google/gemma-4-12B-it` (standard) | `google/gemma-4-12B-it-qat-q4_0-unquantized` |
| Method | QLoRA via Unsloth | QLoRA via Unsloth |
| Adapter rank / alpha | 16 / 16 | 16 / 16 |
| LoRA dropout | 0.0 | 0.0 |
| Target modules | vision, language, attention, MLP | **language, attention, MLP** (vision frozen) |
| Optimiser | AdamW 8-bit | AdamW 8-bit |
| Learning rate | 1e-4 | 2e-4 |
| Scheduler | linear | linear |
| Weight decay | 0.001 | 0.001 |
| Per-device batch | 1 | 4 |
| Gradient accumulation | 16 | 4 |
| **Effective batch** | **16** | **16** |
| Optimisation steps | 60 | 80 |
| Data presented | 960 samples (0.32 epoch) | 1,280 samples (0.43 epoch) |
| Context length | 2,048 tokens | 2,048 tokens |
| **Served at** | **Q8** | **Q4** |
| Training time | 1 h 04 m | 27 m 49 s |
| Hardware | 1 × RTX 5060 Ti 16 GB | 1 × RTX 5060 Ti 16 GB (also serves inference) |

The effective batch size is identical in both runs (1×16 and 4×4). v2 traded per-device batch for a
doubled learning rate, which is the more efficient use of a 16 GB card: four images per forward pass rather
than sixteen sequential micro-steps.

**Training dynamics.** Both runs show a fast fall in training loss over roughly ten steps, from about 3.0
to below 0.6, then a long flat tail: smoothed averages settle at 0.428 (v1) and 0.403 (v2). Both produce a
single large gradient-norm spike early — 171.8 in v1 and roughly 90 in v2 — after which the norm settles
around 1.85 and 2.16 respectively. No gradient clipping was enabled; the optimiser absorbed the spikes
without divergence, but they are the most likely source of run-to-run variation.

**Scale.** At an effective batch of 16, v2's 80 steps present about 1,280 samples, which is 0.43 of an
epoch over 3,000 crops. The adapters are short adaptations, not converged models, and this is visible in
the results.

`[FIGURE 7: training dashboard for v2 — loss, learning rate, gradient norm, validation loss (finetuning_results/fineunev2.png)]`
`![Validation loss](figures/fig08_validation_loss.png)

*Figure 8. Validation loss during fine-tuning. v1 collapses within ten steps and then discriminates nothing; v2 is non-monotone and its lowest point is the final step, not the step-60 checkpoint that was served.*

`[Also insert the raw training dashboards from finetuning_results/finetune1.png and fineunev2.png in the appendix.]``

### 6.5 Evaluation method

The same 400 test crops were sent to both models in the same order, one request per crop, temperature 0,
thinking disabled. Because every model answers identical images, the comparison is **paired**: McNemar's
exact test on the discordant pairs is far more sensitive than comparing two independent confidence
intervals, because item difficulty cancels out. Paired differences in absolute error are reported with a
bootstrap 95% interval.

Metrics, and why each is used:

| Metric | What it means | Why it is reported |
|---|---|---|
| exact match | predicted count equals truth | headline accuracy |
| MAE | mean absolute error in pallets | how far off errors are, not just how often |
| mean signed error | average of predicted minus true | **bias**: positive means systematic over-counting |
| presence precision/recall | treating "≥1 pallet" as the positive class | the binary question actually deployed |
| per-kind breakdown | positive, confuser, background | reveals *what* changed, not just how much |
| baselines | always-zero, majority, prior-guess | a fine-tune must clearly beat these |

A failed or unparseable reply is counted as **wrong**, never dropped.

### 6.6 Results

| Metric | Base (Q4) | **Fine-tune v2 (Q4)** |
|---|---|---|
| **Exact match** | 34.75% | **48.75%** |
| 95% CI | 30.25 – 39.50 | 43.75 – 53.75 |
| **MAE** | 1.108 | **0.825** |
| Within-1 | 77.0% | 83.25% |
| Presence F1 | 0.822 | **0.884** |
| Mean signed error | +0.478 | **0.000** |
| Parse failures | 0 | 0 |
| Median latency | 1.73 s | 1.74 s |

Paired test over 400 identical crops:

```
only the fine-tune right : 82
only the base right      : 26
McNemar exact p          : < 1e-4
MAE improvement          : 0.283 pallets  (95% CI 0.162 – 0.422)
```

Both gains are statistically solid. The single-model confidence intervals overlap, which is exactly why
the paired test is the verdict: for every image the fine-tune loses, it wins more than three.

### 6.7 Where the gain comes from

| | Base | v2 |
|---|---|---|
| Over-counts | 187 | 114 |
| Exact | 139 | 195 |
| Over-counts by three or more | 24 | **9** |
| False positives on empty regions | 100 of 132 (76%) | **44 of 132 (33%)** |
| Missed pallets | 11 | 21 |

The base model is not merely inaccurate, it is **biased upward**: it reads racking, pallet trucks and boxes
as pallets, occasionally returning ten or twelve for an empty region. The fine-tune removes most of that,
taking mean signed error to exactly zero and cutting the long tail of large over-counts from 24 crops to 9.
It pays for this with more missed pallets, which is the correct asymmetry for this application: a phantom
occupancy corrupts the ledger and dispatches staff to an empty slot, while a missed pallet is re-read on the
next frame.

By region kind:

| Kind | n | Base | v2 |
|---|---|---|---|
| background | 44 | 31.8% | **79.5%** |
| confuser | 88 | 20.5% | **60.2%** |
| positive | 268 | 39.9% | 39.9% |

**The entire gain is in rejecting things that are not pallets.** On regions that genuinely contain pallets
the two models are equally accurate, though they agree on only 187 of those 268 crops, so they make
different errors at the same rate. Multi-pallet counting remains unsolved for both, with exact match
between 26% and 41% at four or more pallets and zero at five.

`![Confusion matrices](figures/fig09_confusion_matrices.png)

*Figure 9. Ground truth against predicted pallet count, base model (left) and fine-tune v2 (right). The zero row carries the story: the base model predicts one pallet for 56 empty crops and two for 24 more; the fine-tune gets 88 of 132 right.*`
`![Accuracy by kind and count](figures/fig10_accuracy_by_kind_and_count.png)

*Figure 10. Exact match by region kind (left) and by true pallet count (right). The gain is concentrated in background and confuser regions; the positive class is unchanged.*`

### 6.8 The precision argument, and its limit

| | Base (Q4) | v1 (**Q8**) | **v2 (Q4, QAT)** |
|---|---|---|---|
| Exact match | 34.75% | 41.00% | **48.75%** |
| MAE | 1.108 | 0.950 | **0.825** |
| Mean signed error | +0.478 | +0.400 | **0.000** |
| Over-counts by ≥3 | 24 | 11 | **9** |
| Positive class | 39.9% | 35.1% | **39.9%** |

The earlier fine-tune was served at **Q8**, twice the bit-width and roughly twice the memory, and still
scored seven points lower, with a persistent upward bias and a positive class worse than base. The v2 model
therefore matches or beats a more precise deployment of a differently grounded fine-tune while running at
half the precision. That pattern — confident spurious detections with a long error tail — is the classic
post-training-quantisation failure signature, and its disappearance is consistent with starting from a QAT
checkpoint that already tolerates 4-bit arithmetic.

**The limit must be stated plainly.** v1 and v2 differ in the base checkpoint, in the training recipe *and*
in precision, so this comparison does not isolate the quantisation-aware training on its own. The clean
controls — base QAT at Q4 without fine-tuning, and v2 served at Q8 — were not run. The claim supported by
the evidence is that the QAT-based fine-tune at 4 bits is the best model we have, not that QAT alone causes
the gain.

---

## 7. AI Technique 2 — Knowledge Retrieval

### 7.1 The problem it solves

The assistant has six read-only SQL tools. It fails in a predictable way: it must guess which tool to call
with which arguments, and it can only answer questions whose shape the schema already supports.

| Question | Without retrieval |
|---|---|
| "what happened in aisle C yesterday afternoon?" | no tool has a time filter; the model guesses badly |
| "what should I do with a crushed pallet?" | the answer is a client procedure that is **not in the database at all** |
| "which SKUs are overstocked?" | the concept does not exist; the model invents an answer |

### 7.2 Why retrieval, and what was rejected

The rubric requires two techniques compared and justified. The Assignment 1 plan was to add an object
detector as a counting cross-check. We rejected it at the Phase C gate, for three concrete reasons: it
needs another two gigabytes of libraries, it competes for the single 16 GB card that already serves the 12B
model and would force a smaller number of parallel slots, and it needs box-level annotations for the
deployment imagery, which we do not have.

We also tested the strongest remaining candidate and **rejected it on measurement**. EmbeddingGemma 2
embeds images as well as text, so it could in principle decide whether a slot had changed without invoking
the 12B model. Measured on our own crops:

| Pair | Mean cosine similarity |
|---|---|
| loaded vs loaded | 0.949 |
| empty vs empty | 0.962 |
| bare pallet vs bare pallet | 0.953 |
| loaded vs empty | 0.731 |
| empty vs bare pallet | **0.893** |

The empty-versus-bare similarity sits almost on top of the bare-versus-bare similarity, so the model
cannot reliably distinguish "no pallet" from "bare pallet" — the one distinction the tracker cares about
most. It is also slow: **2.3 s per crop on CPU**, more expensive than the 12B read it was meant to avoid.
That experiment is reported as a negative result rather than quietly dropped.

Retrieval was chosen because it is a genuinely different technique in a genuinely different sub-system, and
because it addresses a demonstrated gap rather than a hypothetical one.

### 7.3 How it works

```
warehouse database ──► documents ──► EmbeddingGemma 2 text encoder (CPU, fp32) ──► 768-d vectors
knowledge/documents/*.md ─────────────┘                                            │
                                                                                    ▼
                                                                       knowledge/index.json
user question ──► query embedding ──► cosine top-k ──► prompt context + search_knowledge tool
```

EmbeddingGemma 2 is Google's open multimodal embedding model (740 M parameters, of which the text backbone
is 270 M). Only the text encoder is loaded, which keeps it on the CPU alongside a GPU used entirely by the
reader. Two details from the model card dictated the implementation:

- **Precision.** The model must run in bf16 or fp32. In fp16 its activation range overflows and it returns
  NaN *silently* rather than raising, so CPU execution uses float32.
- **Task prefixes.** Retrieval is an asymmetric task: queries carry `task: question answering | query: …`
  and documents carry `title: … | text: …`. Omitting the prefix still works but measurably degrades
  quality.

The index is brute-force cosine over a flat JSON file. At a few hundred documents a query takes
milliseconds, so a vector database would be unjustified complexity.

Retrieval is added in two places. The agent receives up to six retrieved snippets **before** it chooses a
tool, which is what fixes questions whose answer exists but whose shape no tool argument matches. It also
gains a read-only `search_knowledge` tool for follow-up questions inside a conversation. Retrieval never
writes: all mutations still pass through the approval gate.

### 7.4 Evaluation method

Forty questions in four groups, answered under two conditions with the same model and temperature:

| Group | n | What it tests |
|---|---|---|
| factual | 12 | answer already in the database — a control, retrieval must not hurt it |
| temporal | 10 | questions about the event history |
| policy | 10 | answers that exist **only** in the uploaded handbook |
| unanswerable | 8 | questions the system cannot know; it must refuse, not invent |

Scoring is mechanical — each question declares substrings any correct answer must contain — so the result
is reproducible rather than a judgement call. Retrieval quality is scored separately as hit-rate at rank
six against the known source document.

### 7.5 Results

| Condition | Overall | factual | temporal | **policy** | unanswerable | median latency |
|---|---|---|---|---|---|---|
| Tools only | 67.5% (27/40) | 83.3% | 70.0% | **20.0%** | 100% | 1.27 s |
| **+ Retrieval** | **92.5% (37/40)** | 91.7% | 80.0% | **100%** | 100% | 1.77 s |

Retrieval hit-rate at rank six on the policy questions: **10 of 10**, nine of them at rank one.

Three things in that table matter more than the headline.

**The gain is where the gap was.** Every other group moves a little; policy goes from two correct out of
ten to ten out of ten. Questions the system simply could not answer now can be answered.

**Refusal is preserved.** Both conditions score 100% on unanswerable questions. Retrieval did not make the
assistant more willing to invent an answer, which is the usual side effect of injecting context.

**The cost is half a second of median latency**, for one embedding call. That is an acceptable trade for
the capability.

The chunking finding, restated because it is the most transferable lesson: the same handbook scored 0 of 10
as a single document and 10 of 10 when split by heading.

`![Retrieval accuracy](figures/fig11_retrieval_by_group.png)

*Figure 11. Assistant accuracy by question group. Policy questions, answerable only from the operator handbook, go from 20% to 100%, while refusal on unanswerable questions is unchanged.*`
`[FIGURE 12: a chat transcript answering a policy question, with the retrieved source visible]`

---

## 8. The Whole System

### 8.1 Architecture

`[FIGURE 13: full architecture diagram — cameras → API → perception → tracker → database → console, with the agent and knowledge base beside it]`

The system is a single FastAPI service exposing 100 operations, a SvelteKit console with sixteen routes,
and a SQLite store. Its decomposition is given in Section 3.4; this section describes how those parts are
deployed and how they behave together.

One process serves the API, the console and the event stream. Perception runs in worker threads inside it,
so a slow model read never blocks a request. The embedding model loads lazily on first use, because it costs
several seconds to initialise and most sessions never ask a knowledge question. The 12B reader runs in a
separate `llama-server` process on the GPU, addressed over HTTP, so it can be restarted, swapped or moved to
another machine without touching the application.

The important structural decision is that **no AI component writes to the database**. The reader returns a
validated object; the tracker decides what it means; the store records it. The assistant reaches data only
through read-only tools and cannot commit anything without an operator approval.

### 8.2 Workflow of one frame

1. A frame arrives for a camera.
2. The database returns that camera's slots, each with a normalised region.
3. Each region is cropped, downscaled and sent to the reader, four at a time.
4. Each reading passes the review gate, then the commit-streak debounce.
5. Changes produce typed events and update the slot state.
6. Everything is published on a server-sent event stream, so the console updates live.

Identity lives in the database, not in the model's context, which is how the system follows many pallets
without the prompt growing.

### 8.3 Integration results

The full pipeline was run over the 28-camera production environment, twice per camera, with no simulation:
upload, crop, real model, tracker, ledger.

| Axis | Result |
|---|---|
| Occupancy | **99.1%** (111 of 112) |
| Load state (loaded vs bare pallet) | **99.0%** (103 of 104) |
| SKU read from label | **96.2%** (77 of 80) |
| Damage | **2 of 2** damaged pallets detected, 0 missed, **0 false alarms** on the other 24 |
| Misplacement | **detected** |
| Unknown SKU | **held in review, not committed** |
| Upload or job failures | **0** |

Damage is reported as recall and false-alarm count rather than as a single accuracy figure, because only
two of the 26 scored slots are damaged: an accuracy of 26 of 26 would mostly measure the 24 undamaged
slots. The two damaged slots are `cam-C3-3` (crushed box, torn wrap) and `cam-C4-3` (tilted load), both
in the ground truth and both flagged.

The single occupancy "miss" is the deliberate unknown-SKU slot: the model read the label correctly, the
tracker refused to commit an SKU that is not in the master, and the item went to review. That is the safety
gate working exactly as designed. The three SKU misses are the same kind of case rather than reading errors:
`cam-B8-4` was read as `SKU-9919` and held for review, and `cam-C3-3` and `cam-C4-3` are unlabelled pallets
in the ground truth, so there was no SKU to report. All three are counted as misses here because the ledger
has no committed SKU for them, which is the conservative choice; none is a misread.

![Production accuracy](figures/fig17_production_accuracy.png)

*Figure 17. Production run accuracy over 112 slots on 28 cameras. The single occupancy miss is the deliberately unknown SKU, held for review rather than committed.*

### 8.4 Human-in-the-loop

The review queue is the product feature that makes the accuracy figures acceptable. Each item shows the
crop the model saw, its reading, the current committed state and a plain-language reason. A reviewer
accepts, rejects or corrects, and every decision is audit-logged. This is where the remaining 51% of
counting errors go: not into the ledger as wrong data, but into a person's queue.

`[FIGURE 14: review queue with one item selected, crop and reading visible]`
`[FIGURE 15: a slot drawer showing the camera view with the slot highlighted, plus the crop]`

### 8.5 Performance

Measured on the production configuration — QAT model at 4 bits, eight parallel slots, MTP enabled,
131,072-token context:

| Metric | Value |
|---|---|
| Cameras swept | 28 |
| Photo uploads (2 per camera, one per simulated cycle) | 56 |
| Crops sent to the VLM (4 per upload) | **224** |
| Total wall time | **344.9 s** |
| Per camera (2 uploads, 8 VLM calls, 8 slots) | 12.3 s |
| Per slot read, amortised | 1.54 s |
| Slot read latency median / p95 / max | 4.84 s / 7.63 s / 8.13 s |
| Slot read latency, first upload of a camera | 7.40 s (median) |
| Slot read latency, second upload of a camera | 4.70 s (median) |

Each camera photo covers four rack positions, so it is cut into four crops and each crop is sent to the
VLM as a separate image; the numbers above count those images, not photos. Each photo was uploaded twice
because a reading must repeat `commit_streak` times before it is committed, so one pass over the warehouse
is 224 completed slot reads. The median single-slot latency is higher than the amortised figure because
eight reads run concurrently: the wall-clock cost of a slot is its latency divided by the parallelism.

The latency distribution is bimodal, and the two modes are not random variation. Splitting the 224 reads by
upload order separates them cleanly: the first upload of a camera reads at a median of 7.40 s and the second
at 4.70 s, and the second upload was faster in 26 of the 28 cameras where both uploads fell inside the
measured window (Figure 16). A camera's first upload of the sweep leaves its state baseline; later uploads
find the slot already settled, and both produce the same ingest outcome in this run. We therefore report
the two medians separately rather than an average, because the pooled median of 4.84 s describes neither
kind of read. We did not profile the server to attribute the 2.9 s difference, so this is a consistent
observation about the measurement, not a measured explanation of its cause; establishing it would need an
instrumented run of the model server, which is outside this project's scope. No extrapolated sweep time for
a larger warehouse is quoted, because a 28-camera run is partly dominated by model warm-up and any
projection would rest on assumptions this data does not test.

`![Latency](figures/fig16_latency.png)

*Figure 16. Per-slot read latency across the measured sweep (n = 224 reads), split by upload order: the first upload of each camera (median 7.40 s) and the second (median 4.70 s).*`

### 8.6 Deployment and operations

The system runs on one workstation: a 12B model at 4 bits served by `llama-server` with eight slots and
MTP, plus the API and console. Training, evaluation and inference use the same RTX 5060 Ti 16 GB.

Operationally the client needs: fixed cameras with stable framing at the rack faces; a label standard
(position, text height, SKU format); an SKU master and a rack/slot map; a GPU workstation; and a named
reviewer per shift to clear the queue. The runbook covers provisioning the warehouse from a directory of
camera POVs, starting the services, ingesting a frame, demonstrating the two seeded faults, and resetting
the demo. Configuration is a single `config.yaml`, with per-role sampling so the reader stays deterministic
at temperature 0 while the assistant runs at 1.

### 8.7 Configuration

| Setting | Vision | Agent | Why different |
|---|---|---|---|
| temperature | **0.0** | **1.0** | the reader is a measurement and must be repeatable; the assistant at 0.0 falls into repetitive tool loops |
| top_p | 1.0 | 0.95 | narrow the agent's distribution without making it deterministic |
| max_tokens | 1,200 | 1,500 | JSON answer vs conversational answer |
| parallel_reads | 8 | — | matches the server's slot count |

Model endpoint, model id, timeout and thinking mode are also per role, so the two can be split across two
servers or two ports without a code change.

---

## 9. Discussion

### 9.1 What worked

**The architecture of distrust.** Treating the VLM as a sensor rather than an authority is what makes an
imperfect model usable. The model is wrong about half the time on hard counting, yet the ledger stays
defensible because nothing enters it without passing a deterministic gate and, when uncertain, a person.

**The dataset design transferred.** Building crops with a deliberate confuser class is what produced the
largest measured improvement — false positives on empty regions falling from 76% to 33% — and that is the
error that matters in a warehouse. The class mix, not the fine-tuning alone, chose what the model would
become good at.

**Quantisation-aware training survived 4-bit deployment.** The deployed model is a 4-bit model. It beats a
Q8 fine-tune by seven points on unseen data. For a project constrained to one consumer GPU, that is the
result that makes the whole thing deployable.

**Retrieval closed a gap that fine-tuning could not.** No amount of perception training teaches a model a
client's damage procedure. Indexing the documents was cheap, fast, and took policy questions from 20% to
100%.

### 9.2 What did not work, and what we learned

**Multi-pallet counting is unresolved.** Exact match at five pallets is 0% for every model tried, and 26–41%
at four or more. This is consistent with the mechanism: the model emits a number as text with no one-to-one
binding between image patches and objects. The deployment is designed around it — one pallet per slot —
rather than pretending it is solved.

**Vision fine-tuning added nothing measurable.** v1 adapted the vision tower and scored below base on the
positive class. v2 froze it and recovered base parity while keeping the gains. The lesson is that the
text-side adaptation, which determines format and refusal behaviour, dominated the vision-side adaptation.

**Image embeddings could not separate our classes.** Measured and rejected (Section 7.2), rather than
assumed to work.

**A long document is not retrievable.** The chunking finding cost us one evaluation cycle and is the single
most transferable implementation lesson in the project.

**Small batches make long training runs look converged.** Both fine-tunes show flat training loss, but
presented less than half an epoch. The flat curve reflects few updates, not convergence.

### 9.3 Threats to validity

1. **Small test sets.** 400 crops give roughly a five-point interval; rows at five and six pallets contain
   thirteen items each and are indicative only.
2. **One unseen environment.** Generalisation to a fifth warehouse is not measured.
3. **Incomplete annotations.** LOCO boxes are not exhaustive, so some "background" crops contain
   unannotated pallets, which penalises both models on the class the fine-tune improved most.
4. **Synthetic production imagery.** The 28 camera POVs are generated; the labels are rendered by a script,
   so OCR difficulty is lower than a real shrink-wrapped label under glare.
5. **Confounded quantisation comparison.** v1 and v2 differ in checkpoint, recipe and precision together.
6. **Substring scoring for the assistant.** It measures whether the expected fact appears, not how well the
   answer reads.
7. **Single run per configuration.** No seed variance is available for any model.

### 9.4 What the results mean for the client

The system is deployable for **occupancy and condition**, with human review, on hardware the client already
has. It is not deployable as an unattended counting system for dense racking. The honest operational claim
is: *it tells you what is empty, what is misplaced, what is damaged, and where a product is, with a review
queue for the cases it cannot decide — and it does so continuously instead of once a quarter.*

### 9.5 Future work

- Finish the missing quantisation controls: base QAT at Q4 without fine-tuning, and v2 at Q8.
- Evaluate the step-80 checkpoint, which had lower validation loss than the step-60 weights we served.
- Train the reader for bare and unloaded pallets, which the current dataset does not represent.
- Add per-write index updates so retrieval stays current without a full rebuild.
- Extend the review queue into a batched, keyboard-driven workflow for high-volume warehouses.

---

## 10. Conclusion

WareSight is a complete, working AI system that turns fixed warehouse cameras into an inventory sensor. Two
AI techniques are used where each belongs: a fine-tuned, schema-constrained vision–language model reads
each slot, and an embedding-based retrieval layer supplies the assistant with the records and procedures the
database cannot hold. Everything else — the review gate, the debounce, the tracker, the audit trail — is
deliberately deterministic, because that is what makes an imperfect model safe to deploy.

On held-out data from an unseen warehouse, fine-tuning on the quantisation-aware checkpoint raised exact
pallet counting from 34.75% to 48.75% and cut mean absolute error by 0.28 pallets, with the improvement
concentrated in rejecting non-pallets: false positives on empty regions fell from 76% to 33%. Knowledge
retrieval raised assistant accuracy from 67.5% to 92.5%, and policy questions from 20% to 100%, without
increasing invented answers. The integrated system ran on 112 slots with 99.1% occupancy accuracy, detected
both damage cases and the seeded misplacement, and held the deliberately unknown SKU for review instead of
committing it. It sweeps a 28-camera warehouse in under six minutes on a single 16 GB GPU.

The limitations are stated as plainly as the results. Multi-pallet counting is unsolved. Vision-side
fine-tuning added nothing. The recorded image-embedding approach was rejected on measurement. The
quantisation comparison confounds training recipe with precision. What remains is a system whose failures
are visible, bounded and routed to a person — which is the property that matters most in a warehouse.

---

## References

Mayershofer, C., Holm, D.-M., Molter, B., & Fottner, J. (2020). LOCO: Logistics objects in context. In
*2020 19th IEEE International Conference on Machine Learning and Applications (ICMLA)* (pp. 612–617). IEEE.

NASA. (2007). *NASA systems engineering handbook* (NASA/SP-2007-6105 Rev 1). National Aeronautics and Space
Administration. https://www.nasa.gov/wp-content/uploads/2018/09/nasa_systems_engineering_handbook_0.pdf

Naumann, A., Hertlein, F., Dörr, L., Thoma, S., & Furmans, K. (2023). *Literature review: Computer vision
applications in transportation logistics and warehousing* (arXiv:2304.06009).
https://arxiv.org/abs/2304.06009

Schechter Vera, H., Dua, S., & EmbeddingGemma Team. (2026). *EmbeddingGemma 2: Unified and efficient
multimodal representations* (arXiv:2610.37364). https://arxiv.org/abs/2610.37364

Google DeepMind. (2026). *EmbeddingGemma 2* [Model card]. Hugging Face.
https://huggingface.co/google/embeddinggemma-2

Unsloth. (n.d.). *Fine-tuning guide*.
https://unsloth.ai/docs

Willison, S. (2023, April 25). *The Dual LLM pattern for building AI assistants that can resist prompt
injection*. https://simonwillison.net/2023/Apr/25/dual-llm-pattern/

Koorts, A. (n.d.). *Hybrid project management*. LinkedIn.
https://www.linkedin.com/pulse/hybrid-project-management-andre-koorts

`[ADD: any additional tools or tutorials you cite — see the declaration in Appendix B]`

---

## Appendix A — Software tools (evidence)

The four required categories are described in Section 3.3 with their purpose and how they shaped the work.
This appendix holds the supporting evidence: one screenshot per tool showing it in use on this project.

The brief states that if the team does not report any of the four categories, **the project will not be
marked**, so check all four are present and visible.

| Category | Evidence to insert |
|---|---|
| Project management | board at closeout, showing phase columns and completed deliverables |
| Version control | commit history or a reviewed pull request |
| Collaboration | an issue thread or PR review comment that led to a design change |
| Communication | a session summary or the group channel, with dates visible |

`[INSERT: four screenshots, one per row. Full-window captures, dates visible, no private contact details.]`

---

## Appendix B — Declaration of AI tool use

Tools were used for code assistance and for drafting prose, with all outputs reviewed and the code verified
by tests. Declare per the unit's generative-AI referencing guidance, and include the prompts.

| Tool | Used for | Prompts included |
|---|---|---|
| `[assistant name]` | scaffolding, refactoring, drafting documentation sections, debugging | Appendix C |

`[INSERT: the prompt log. State explicitly what was written by the team unaided — the system design, the
dataset rules, the evaluation design and all reported numbers were produced by the team running their own
code.]`

---

## Appendix C — Prompts used with AI tools

`[INSERT: paste the prompts, grouped by purpose. Screenshots are acceptable and often preferred. At minimum
include: the prompt used to draft the report, the prompts used to generate debug code, and any prompt used
to explain an error message.]`

---

## Appendix D — Evidence files

Every number in this report is reproducible from these files in the submitted repository.

| Evidence | File |
|---|---|
| Base model, 400 test crops | `results/base_test.json` |
| Fine-tune v2, 400 test crops | `results/tuned_test-v2.json` |
| Earlier fine-tune (Q8) | `results/tuned_test.json` |
| Paired comparison | `python -m eval.eval_crops compare results/base_test.json results/tuned_test-v2.json` |
| Production replay, per slot | `results/prod_replay.json` |
| Production scoring | `results/prod_score.json` |
| Server performance | `results/metrics/20261105T102618Z_mtp-np8-ctx64k.json` |
| Assistant evaluation | `results/retrieval_eval.json` |
| Question set | `tools/questions.json` |
| Dataset plan and rejections | `data_prep/loco_recipe/plan_summary.json` |
| Training configuration | `docs/DATASET_AND_TRAINING.md` |
| Evaluation methodology | `docs/EVALS_README.md` |
| Retrieval implementation | `docs/KNOWLEDGE_RETRIEVAL.md` |
| Configuration reference | `docs/CONFIGURATION.md` |
| Operations runbook | `docs/PRODUCTION_RUNBOOK.md` |

Code listings belong here if the unit requires them; otherwise point at the repository paths above.

---

## Appendix E — Figures checklist

Seven figures are generated from the result files and are already embedded in the report. Ten must be
captured or drawn by hand.

### Already generated

Regenerate at any time with `python -m tools.make_report_figures` (writes to `docs/figures/`).

| Figure | Content | File |
|---|---|---|
| 3 | Crops per split by kind; count balance | `figures/fig03_dataset_split.png` |
| 8 | Validation loss, v1 vs v2 | `figures/fig08_validation_loss.png` |
| 9 | Confusion matrices, base vs fine-tune | `figures/fig09_confusion_matrices.png` |
| 10 | Accuracy by kind and by true count | `figures/fig10_accuracy_by_kind_and_count.png` |
| 11 | Assistant accuracy by question group | `figures/fig11_retrieval_by_group.png` |
| 16 | Slot read latency by upload order | `figures/fig16_latency.png` |
| 17 | Production run accuracy | `figures/fig17_production_accuracy.png` |

### Still to capture

| Figure | What to capture | Where it comes from |
|---|---|---|
| 1 | NASA life-cycle diagram, Pre-Phase A shaded through Phase F | redraw, extend the Assignment 1 figure |
| 2 | Three QA contact sheets with boxes drawn | `data_prep/data_out/qa/*_contact_sheet.jpg` |
| 4 | One camera POV with the four slot regions outlined | `dataset/generated/production/cam-A1.jpg`, or screenshot the zone page |
| 5 | Labelled contact sheet, 28 thumbnails | `dataset/generated/contact_sheet.jpg` |
| 6 | Knowledge tab with a search result and scores | Settings → Knowledge |
| 7 | Raw training dashboard for v2 | `finetuning_results/fineunev2.png` |
| 12 | Chat transcript answering a policy question | `/chat`, ask "what should I do if a pallet is crushed?" |
| 13 | Full system architecture, S1–S7 | redraw from the Assignment 1 Figure 2 |
| 14 | Review queue with an item selected | `/review` |
| 15 | Slot drawer with camera view and crop | click any slot tile |

Additional evidence for Section 3.3 (one per tool):

| Figure | What to capture |
|---|---|
| 3.3-a | Project board at closeout, phase columns visible |
| 3.3-b | Commit history or a reviewed pull request |
| 3.3-c | An issue or PR review comment that changed a design decision |
| 3.3-d | A post-session summary message in the team channel |

**Screenshot recipes.** For figures 6, 12, 14 and 15 use a window at least 1400 px wide so the panels are
readable when printed. For figure 12, wait for the answer to finish before capturing, so the retrieved
source and citations are visible.

## User Guide

### What the operator does

1. **Open the console** and check the overview: occupied, empty, needs review, wrong location, damaged.
2. **Work the review queue.** Each item shows the crop, the model's reading and the reason it was held.
   Accept, reject, or correct it. Every decision is audit-logged.
3. **Watch the event log** for misplacements and damage.
4. **Ask the assistant** questions in plain language. It reads inventory and the handbook; it cannot change
   stock without approval.
5. **Ingest a frame manually** from the Ingest page when a camera is not on a schedule. Upload the same
   frame twice: the tracker commits only after two agreeing readings, which is deliberate anti-flicker
   behaviour.

### What the developer runs

```bash
# 1. environment
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu

# 2. configuration: model endpoint and sampling
$EDITOR config.yaml          # vision/agent base_url, model, temperature

# 3. verify the model server is reachable
python -m waresight.cli check

# 4. build the warehouse from a folder of camera POVs
python -m tools.provision_production --db /tmp/ws_prod2/prod.db

# 5. run
WARESIGHT_DB=/tmp/ws_prod2/prod.db WARESIGHT_MEDIA_DIR=/tmp/ws_prod2/media \
WARESIGHT_AUTH=off WARESIGHT_MOCK=0 WARESIGHT_AUTO_SEED=0 \
  uvicorn waresight.api.main:app --host 127.0.0.1 --port 8020

# 6. console
cd frontend && API_ORIGIN=http://127.0.0.1:8020 yarn dev
```

### Reproducing the results

```bash
# dataset (needs the LOCO images)
python -m data_prep.build_loco_dataset plan   --coco <loco-all-v1.json> --out data_prep/data_out --seed 304
python -m data_prep.build_loco_dataset render --recipe data_prep/loco_recipe/recipe.jsonl \
       --dataset-root dataset --out data_prep/data_out --splits train val test

# perception evaluation
python -m eval.eval_crops run --data-dir data_prep/data_out --split test \
  --base-url <server>/v1 --model <served id> --name base-test --out results/base_test.json --workers 4

# assistant evaluation
python -m tools.eval_retrieval --conditions tools retrieval --out results/retrieval_eval.json

# system evaluation
python -m tools.replay_production --images dataset/generated/production --repeat 2 --out results/prod_replay.json
python -m tools.score_production --replay results/prod_replay.json --truth dataset/generated/production/truth.json

# performance
python -m tools.measure_metrics --label <name>

# tests
python -m pytest -q
```

### Versions

| Component | Version |
|---|---|
| Python | 3.14 |
| FastAPI / Uvicorn | ≥ 0.115 / ≥ 0.30 |
| PyTorch (CPU) | 2.15.0+cpu |
| sentence-transformers | ≥ 5.0 |
| SvelteKit | 3 (adapter-node) |
| Model server | llama.cpp (`llama-server`), 131,072-token context, 8 slots, MTP |
| Vision model | Gemma 4 12B QAT, QLoRA fine-tune, served at Q4 |
| Embedding model | `google/embeddinggemma-2` (text encoder, CPU, float32) |

### Datasets

| Dataset | Source | Splits | Licence |
|---|---|---|---|
| LOCO | Mayershofer et al. (2020) | train = subsets 2/3/5, val = subset 1, test = subset 4 | public domain |
| Mock production POVs | generated by the team | 28 cameras × 4 slots | team work |
| Warehouse handbook | written by the team (synthetic SOP) | — | team work |
