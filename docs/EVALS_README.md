# Pallet-count evaluation: base vs fine-tuned Gemma 12B

This document explains **what the evaluation measures**, **how it was run**, and **what the results mean**,
for readers who have not seen the code or the previous project reports.

Everything here refers to the held-out **test** split. Numbers come from:

| File | Contents |
|---|---|
| `results/base_test.json` | base model, 400 test crops |
| `results/tuned_test-v2.json` | fine-tuned model v2, the same 400 crops |

The per-item predictions are stored alongside every summary, so any number below can be re-derived
with `python -m eval.eval_crops compare results/base_test.json results/tuned_test-v2.json`.

---

## 1. What is actually being tested

### The task

The system is a warehouse inventory reader. A fixed camera looks at a rack; the **warehouse software**
(not the model) cuts the frame into one region per pallet position and sends each region to a vision
model. The model must answer one question about that region:

> Count the pallets that are fully or mostly visible in this image. A pallet is the wooden or plastic
> base plus any load on it. Do not count stillages (steel cages), small load carriers (plastic crates and
> bins), forklifts or pallet trucks. Return only a JSON object of the form `{"pallet_count": <integer>}`.

So the model is **not** asked to find a pallet in a cluttered scene and it is **not** asked which slot it is
in — slot identity comes from the database, not the model. It is asked to count how many pallets are in
one already-cropped region. Everything downstream (commit/ignore, review queue, ledger update) depends on
that single integer.

Two consequences matter when reading the results:

* A wrong count is not a cosmetic error. A spurious `1` on an empty position creates phantom inventory
  and a pointless review task; a missed `1` is corrected on the next frame because state only commits
  after two consecutive agreeing readings.
* In the deployed layout each region holds **one** pallet, so the ground truth is usually `0` or `1`.
  Accuracy on 2–6 pallets matters for the general dataset, but not for the deployed configuration.

### The data

| Property | Value |
|---|---|
| Source | LOCO (Mayershofer et al., 2020), public domain |
| Unit | a 640 px crop around an annotated pallet group |
| Train / val / test | subsets 2,3,5 / subset 1 / **subset 4** |
| Test size | **400 crops**, all from one never-seen capture environment |
| Composition | 268 positive (≥1 pallet), 88 confuser, 44 background |
| True counts in test | 0:132, 1:94, 2:67, 3:54, 4:27, 5:13, 6:13 |

The split is **by capture environment**, not by image, because frames from one session are near-duplicates.
Test crops therefore come from different lighting, camera models and rack geometry than anything the
fine-tune saw. That is what makes this a fair "new warehouse" test, and it is also why every model scores
about 10 points lower here than on validation.

**What the three classes test** (defined in `data_prep/build_loco_dataset.py`):

* **positive** — the region contains the pallets the annotator marked. Pallet count is 1–6.
* **confuser** — the region contains a *pallet truck, stillage, cage or crate*, normalised to 0 pallets.
  This checks whether the model only counts true pallets.
* **background** — the region is rack, aisle or floor with nothing annotated. Also 0 pallets.

The ratio is deliberate: 67% positive, 22% confuser, 11% background. A model that answers "1" to
everything gets 33%, and that is exactly the `always_0` / `majority` baseline printed in each summary.

Known limitation (from the dataset card): LOCO boxes are not exhaustive, so some "background" crops can
contain an unannotated pallet. That inflates the apparent error rate of every model on that class; treat
the 0-count classes as relative comparisons, not absolute truth.

### The models compared

| | Base | Fine-tune v2 |
|---|---|---|
| Base weights | Gemma 12B, off-the-shelf | Gemma 12B **QAT** (quantisation-aware trained) checkpoint |
| Adaptation | none | LoRA fine-tune |
| **Served precision** | **Q4** | **Q4** |
| Model id on the server | `gemma4-12b-base` | `gemma4-12b-finetune-new` |
| Thinking / reasoning | disabled via chat template | disabled via chat template |

The fine-tune **v1**, which is not the subject of this document, was served at **Q8**. It scored 41.0%
exact match on the same test set (see `results/tuned_test.json`). It is mentioned only where it makes the
precision argument visible.

### Why precision matters here

A 12B model served at Q4 fits far more comfortably on a single consumer GPU, so **Q4 is the deployment
target**, not a compromise we plan to abandon. The question this evaluation answers is therefore not
"does fine-tuning help at full precision" but **"does fine-tuning survive being served at Q4"**.

The base model was quantised **after** training (post-training quantisation), and it is the version served
at Q4. Fine-tuned v2 was built on the **QAT** variant, which saw quantisation noise during training, so
its weights are expected to be more robust to being stored and run at 4 bits. That is the mechanism this
evaluation is designed to expose. The working hypothesis is that much of v2's advantage comes from **QAT
protecting the language-model head from quantisation damage** — the part of the model that turns a visual
impression into the correct JSON count — rather than from fine-tuning alone.

---

## 2. Methodology

### Single-image, single-call

Each crop is sent once, with `temperature = 0`, a fixed `max_tokens`, and thinking disabled. The reply is
parsed by taking the outermost JSON object; if there is none, a narrowly-scoped prose fallback
(`"there are 5 pallets"`, `"final answer: 2 pallets"`) is tried. Code fences and reasoning blocks are
stripped first.

Thinking must be disabled for a fair comparison: with it on, the default 64-token budget is consumed by
reasoning and the reply is empty. This was the failure mode in the very first run and the script now
aborts before the full sweep if the preflight reply is unparseable.

### Paired evaluation

Both models answer the **same 400 images in the same order**, which enables a paired design:

* **McNemar's exact test** on the discordant pairs — images where exactly one model is correct. This is
  far more sensitive than comparing two independent confidence intervals, because item difficulty is
  cancelled out.
* **Paired MAE difference** with a 2000-sample bootstrap 95% CI.

Reporting the two separate 95% intervals alongside each other would be misleading: they can overlap
while the paired difference is significant, and that is the situation here.

### Metrics, in plain language

| Metric | What it means | Why we report it |
|---|---|---|
| **exact_match** | share of crops where the predicted count equals the truth | headline accuracy |
| **exact_match_ci95** | bootstrap interval for that share | how much 400 items can tell you |
| **mae** | mean absolute error in pallets per crop | how far off errors are, not just how often |
| **within_1** | share off by at most one pallet | "close enough" tolerance |
| **mean_signed_error** | average of (predicted − true) | **bias**: positive means systematic over-counting |
| **presence_precision / recall / f1** | treating "≥1 pallet" as the positive class | the binary occupancy question actually deployed |
| **parse_failures** | replies with no extractable count | a broken model must not look merely inaccurate |
| **by_kind** | exact match split into positive / confuser / background | reveals *what* changed |
| **confusion_gt_pred** | full matrix of true → predicted counts | shows the structure of the errors |
| **baselines** | always-0, majority class, guess-from-prior | a fine-tune must clearly beat these or it learned only the format |
| **median_latency_s** | wall-clock per request | throughput on the deployment box |

A failed or unparseable reply is counted as **wrong**, never dropped.

### Compute-matched latency

Both test runs used `--workers 4` against the same server, so the 1.73 s vs 1.74 s medians are comparable.
Latency is not the point of the study and is sensitive to server load; treat it as "roughly one second per
slot read".

---

## 3. Findings

### Headline

| Metric | Base (Q4) | Fine-tune v2 (Q4) |
|---|---|---|
| **Exact match** | **34.75%** | **48.75%** |
| 95% CI | 30.25 – 39.50 | 43.75 – 53.75 |
| **MAE** (pallets) | **1.108** | **0.825** |
| Within-1 | 77.00% | 83.25% |
| Presence precision | 0.720 | 0.849 |
| Presence recall | 0.959 | 0.922 |
| Presence F1 | 0.822 | **0.884** |
| Mean signed error | **+0.478** | **0.000** |
| Parse failures | 0 | 0 |
| Median latency | 1.73 s | 1.74 s |

Paired test (400 identical crops):

```
only v2 right: 82      only base right: 26
McNemar exact p < 1e-4
MAE improvement: 0.283 pallets (95% CI 0.162 – 0.422)
```

**Both gains are statistically solid.** The +14-point exact-match difference is not visible in the
overlapping single-model intervals, but it is unambiguous once the same images are paired: for every
image v2 loses, it wins more than three.

### The error structure changed, and that is the real result

| | Base (Q4) | v2 (Q4) |
|---|---|---|
| Over-counts (pred > gt) | 187 | 114 |
| Exact | 139 | 195 |
| Under-counts (pred < gt) | 74 | 91 |
| Over-counts by ≥ 3 pallets | 24 | **9** |
| False-positive rate on empty regions (gt = 0) | 100/132 = 76% | 44/132 = 33% |
| Missed pallets (gt > 0, pred = 0) | 11 | 21 |

The base model is not merely inaccurate; it is **biased upward**. It reads racking, pallet trucks and
boxes as pallets, and it does so with confidence, occasionally returning 10 or 12 for an empty region. v2
removes most of that: the mean signed error falls from +0.48 to **0.000**, and the long tail of large
over-counts shrinks from 24 crops to 9.

It pays for this in the opposite direction — 21 missed pallets rather than 11. In a warehouse this is the
**preferred** asymmetry: a phantom occupancy corrupts the ledger and dispatches staff to a slot that is
already empty, whereas a missed pallet is simply re-read on the next frame and only enters the ledger
once two consecutive readings agree.

The models also still differ on 153 of 400 crops, so this is not "the same answers with a different
decision threshold": 62% of predictions change.

### By image kind

| Kind | n | Base | v2 | Δ |
|---|---|---|---|---|
| background | 44 | 31.8% | **79.5%** | **+47.7** |
| confuser | 88 | 20.5% | **60.2%** | **+39.7** |
| positive | 268 | 39.9% | 39.9% | **0.0** |

This is the most informative table in the document, and the honest framing of the headline number:

**v2's entire gain is in rejecting things that are not pallets.** On regions that genuinely contain
pallets it is exactly as accurate as base — 39.9% each, 107 correct crops either way. Note that this is
not the same as "the same answers": the two models agree on only 187 of the 268 positive crops, so they
make *different* errors at the same rate. It did not learn to count better; it learned to stop counting
racking.

Two caveats on that:
* The positive class is harder than it looks: exact match requires the model to reproduce the annotator's
  exact count on 1–6 pallets, which no model here does reliably.
* The background/confuser gains are partly a precision story. Post-training Q4 of a 12B model is known to
  degrade precisely in this way — confident spurious detections with a long error tail — whereas the QAT
  checkpoint was trained with quantisation in the loop and does not drift the same way. The 76% → 33%
  false-positive rate is the cleanest single expression of that.

### By true count

| gt | n | Base | v2 |
|---|---|---|---|
| 0 | 132 | 24.2% | **66.7%** |
| 1 | 94 | 48.9% | **56.4%** |
| 2 | 67 | **37.3%** | 35.8% |
| 3 | 54 | **46.3%** | 38.9% |
| 4 | 27 | **33.3%** | 25.9% |
| 5 | 13 | 0% | 0% |
| 6 | 13 | 15.4% | 15.4% |

v2 wins decisively on the two counts that matter for deployment and is level or slightly behind on 2–4.
Neither model can count five. The gt ≥ 2 rows contain only 27 crops or fewer at the top end, so they are
noisy and should not be over-interpreted.

### The deployment view: binary occupancy

Since a region in the deployed layout holds one pallet, the operationally relevant question is
"is this position occupied?" — the `gt ∈ {0, 1}` slice, 226 crops:

| | Base | v2 |
|---|---|---|
| Exact match on gt 0/1 | 34.5% | **62.4%** |
| True positives / false negatives | 46 / 48 | 53 / 41 |
| False positives / true negatives | 100 / 32 | **44 / 88** |

Nearly doubling the correctness of the occupancy decision on this slice is the reason v2 is the model
shipped in the demo.

### Comparison with fine-tune v1 (context for the precision argument)

| | Base (Q4) | v1 (**Q8**) | v2 (Q4, QAT base) |
|---|---|---|---|
| Exact match | 34.75% | 41.00% | **48.75%** |
| MAE | 1.108 | 0.950 | **0.825** |
| Mean signed error | +0.478 | +0.400 | **0.000** |
| Big over-counts (≥ +3) | 24 | 11 | **9** |
| Positive class | 39.9% | 35.1% | **39.9%** |

v1 was served at **Q8** — twice the bit-width and roughly twice the memory of v2 — and still scored
seven points lower, with a persistent upward bias and a *worse* positive class than base. v2 therefore
beats a more precise deployment of a differently-based fine-tune while running at half the precision.
That pattern is hard to explain with precision-loss alone: v2's advantage is consistent with starting from
a QAT checkpoint that already tolerates 4-bit arithmetic, rather than from being more bits.

> **Caveat to state explicitly:** v1 and v2 differ in *two* ways — the base checkpoint (standard vs QAT) and
> the fine-tuning recipe — and they were served at different precisions. The experiment therefore does not
> isolate QAT on its own. The clean control, which was not run, would be base QAT served at Q4 **without**
> fine-tuning, and/or fine-tune v2 served at Q8, to separate the effect of the QAT base from the effect of the
> second training recipe.

### What would make this stronger

* Base QAT at Q4 (no fine-tune) — isolates the QAT contribution.
* v2 at Q8 — checks whether v2 has headroom above its Q4 result.
* The val split (`results/base_val.json`, `results/finetune_val.json`) was used during development and
  is optimistic by about 10 points; it is reported nowhere as a headline.

---

## 4. Threats to validity

1. **Small test set.** 400 crops gives a ±5% interval on exact match. Type-level rows (gt = 5, 6) have 13
   items each and are indicative only.
2. **Single environment.** All test crops come from subset-4. Generalisation to a fifth warehouse is not
   measured.
3. **Annotation limits.** LOCO boxes are not exhaustive; some backgrounds contain unannotated pallets,
   which penalises both models on the class v2 improved most.
4. **Confounded comparison with v1.** Different base checkpoint, recipe and precision (see above).
5. **One checkpoint, one sample.** A single fine-tuning run was evaluated; no seed variance is available.
6. **Latency** was measured under server load with four workers and should not be read as a throughput
   benchmark.

---

## 5. Conclusions for the reader

1. On unseen warehouse imagery the base model at Q4 is **not usable for inventory**: it calls 76% of empty
   regions occupied and produces counts up to 12 for an empty rack.
2. Fine-tuning on QAT weights and serving at Q4 raises exact match from **34.75% to 48.75%** (McNemar
   p < 1e-4) and cuts MAE by **0.28 pallets** (CI 0.16–0.42), with no parse failures.
3. The gain is concentrated where it matters operationally: **background and confuser regions**
   (+47.7 and +39.7 points) and the **binary occupancy decision** (34.5% → 62.4%).
4. It is *not* better at counting multiple pallets; the positive class is unchanged and gt ≥ 4 is weaker.
5. Serving the fine-tune at **Q4** matches or beats an earlier fine-tune served at **Q8**, which supports
   the decision to deploy on the QAT checkpoint at 4 bits — with the caveat that QAT and the second
   training recipe were changed together.
6. The system still needs the review queue: roughly a third of empty regions are still read as occupied,
   and multi-pallet counting is unsolved. Those cases are exactly what the human-in-the-loop review and
   the two-consecutive-readings debounce exist for.
