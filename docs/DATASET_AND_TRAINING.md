# Dataset recipe and fine-tuning procedure

This document explains how the fine-tuning set was built and how the model was trained. It is the
"methods" companion to `docs/EVALS_README.md`, which covers how the result was measured.

Everything here is reproducible from the repository:

| Artefact | Path |
|---|---|
| Dataset builder (plan + render stages) | `data_prep/build_loco_dataset.py` |
| Crop plan, with every accepted and rejected window | `data_prep/loco_recipe/recipe.jsonl` |
| Plan summary: quotas, histograms, rejection counts | `data_prep/loco_recipe/plan_summary.json` |
| Rendered splits (prompt + answer) | `data_prep/data_out/{train,val,test}.jsonl` |
| Per-crop metadata (kind, source, window, scale) | `data_prep/data_out/{split}_meta.jsonl` |
| HF-format copies | `data_prep/data_out/{split}.parquet` |
| Dataset card | `data_prep/data_out/dataset_card.md` |
| QA contact sheets (20 crops per split, boxes drawn) | `data_prep/data_out/qa/{split}_contact_sheet.jpg` |
| Training dashboards (loss, LR, grad norm, eval loss) | `finetuning_results/finetune1.png`, `fineunev2.png`, `finetunev2checkpoint60results.png` |

The plan is deterministic: `seed = 304`, 3000 train / 400 val / 400 test crops requested. The rendered
plan carries a content hash, `75e2a172d0816762`, so a rebuild can be checked for drift.

---

## 1. Why the dataset is not simply "LOCO images"

Two problems make LOCO unusable as-is for this system.

**The task is not object detection.** In production, the warehouse software knows which region of the
frame belongs to which pallet position, from a one-off calibration step. The model never has to find a
pallet in a cluttered aisle; it only has to say how many pallets are in one already-cut region. Training
on whole photos with bounding-box supervision would teach the wrong job.

**False positives are the dominant real-world failure.** A fixed camera pointed at a rack will spend most
of its life looking at the same pallets. The expensive mistake is not missing a pallet (the next frame
catches it, and state only commits after two consecutive agreeing readings) but inventing one from
racking, a pallet truck, or a plastic crate. A dataset of pallet photos only would never teach the model
what *not* to count.

So the builder converts LOCO annotations into **crops labelled with an exact integer count**, and forces
a deliberate mix of positives and hard negatives.

---

## 2. Stage 1 — planning crops from annotations

`build_loco_dataset.py plan` reads the LOCO COCO json and emits `recipe.jsonl`. No images are needed at
this stage, which is why it is separated from rendering: the plan is cheap, reviewable, and hashable.

### 2.1 Labels come from geometry, not from the annotation

For every candidate window, each pallet box is measured by the fraction of its area inside the window:

| Fraction of pallet inside the window | Outcome |
|---|---|
| ≥ 0.60 | **counted** (adds 1 to the label) |
| 0.15 – 0.60 | **crop rejected** as ambiguous |
| < 0.15 | ignored (effectively outside) |

A counted pallet is also rejected if it is "tiny" relative to the window (`tiny_frac = 0.02`, i.e. its
area is under 2% of the crop). The rule is deliberately conservative: a crop is thrown away whenever its
label would need a judgement call, because a noisy label teaches the model to guess, and the model's
guesses are exactly what this project is trying to eliminate.

The label stored in `train.jsonl` is then a single integer:

```json
{"id": "train_00000", "image": "images/train/train_00000.jpg",
 "instruction": "<fixed prompt>", "output": "{\"pallet_count\": 6}"}
```

### 2.2 Window construction

Positive crops are anchored on a pallet and then jittered, so the model does not learn "the pallet is
always centred":

* window side = long side of the anchor box × `uniform(1.25, 2.6)` (the first retry of each attempt uses
  a tighter `0.9×–1.6×` range to keep pallets large);
* aspect ratio `width/height` drawn from `uniform(0.85, 1.40)`;
* centre jittered by up to ±15% of the window in each axis;
* clamped inside the source image.

Confuser crops are anchored on a *look-alike* instead: `small_load_carrier`, `stillage`, `pallet_truck`
or `forklift`, and accepted **only if the resulting window contains zero pallets**. Background crops are
placed at random in the image and likewise accepted only if they contain zero pallets.

Each source image contributes at most **3 crops** for positives and **2** for negatives, and a new window
is rejected if it overlaps an existing one from the same image with IoU > 0.5. This prevents the model
from seeing the same rack five times with small offsets.

### 2.3 Class mix and count balance

Each split is built to a target composition:

| Kind | Share of split | Purpose |
|---|---|---|
| positive | 67% | regions containing 1–6 pallets |
| confuser | 22% | look-alikes that must be counted as 0 |
| background | 11% | empty rack, aisle, floor |

Within positives, the count distribution is **not** left to nature. LOCO is dominated by crowded scenes
(about 27% of annotated frames have eight pallets or fewer, and the rest are denser still), so sampling
naively would produce a model that always answers "many". Counts are quota-sampled to:

```
1 : 0.35   2 : 0.25   3 : 0.20   4 : 0.10   5 : 0.05   6 : 0.05   (max_count = 6)
```

A pallet must also have a short side of at least **96 px** (`min_short`) to be used as an anchor, so the
crop looks like a pallet filling a slot rather than a speck in a distant aisle. Windows whose long side is
below 160 native pixels are rejected as too small to be legible.

### 2.4 Rejection accounting

Nothing is silently dropped. The planner counts every rejected window by reason, which is what makes the
dataset auditable:

| Reason | Train | Val | Test |
|---|---|---|---|
| pallet cut by window edge | 35,153 | 3,039 | 5,274 |
| tiny pallet in window | 18,067 | 1,407 | 3,162 |
| count quota full | 6,355 | 1,312 | 976 |
| window too small | 674 | 154 | 133 |
| overlaps earlier crop | 411 | 84 | 29 |
| count out of range | 402 | 21 | 42 |
| non-negative window (pallet found in a negative) | 708 | 77 | 89 |

The last row is worth noting: it records how often a randomly placed "background" window turned out to
contain a pallet, and was therefore discarded instead of being labelled 0.

---

## 3. Stage 2 — rendering crops

`build_loco_dataset.py render` re-reads the plan, cuts each window from its source image in the
`dataset/` folder, and writes JPEGs.

* **Output size:** long side rescaled to **640 px**, with upscaling capped at **2.0×** so a small source
  window is not blown up into mush. Median output long side is 640 px; 2,572 of the 3,000 train crops were
  upscaled.
* **Encoding:** JPEG quality 92.
* **Missing sources:** reported, not skipped silently. The final build had 0 missing images and 0
  size-mismatched images, so every label matches the pixels it was computed from.
* **Per-crop metadata** is written to `{split}_meta.jsonl` (`kind`, `subset`, `count`, source path,
  window coordinates, rendered size, scale factor). This is what later allows results to be reported per
  class and per true count.
* **QA sheets:** 20 crops per split, drawn with green boxes for counted pallets and blue for look-alikes,
  so a human can verify the labels without opening the data.

The prompt is identical in every sample and identical to the one used at inference time:

> You are the vision component of a warehouse inventory system. Count the pallets that are fully or
> mostly visible in this image. A pallet is the wooden or plastic base plus any load on it. Do not count
> stillages (steel cages), small load carriers (plastic crates and bins), forklifts or pallet trucks.
> Return only a JSON object of the form `{"pallet_count": <integer>}`.

---

## 4. Splits

Split **by capture environment**, not by image:

| Split | LOCO environments | Crops | Source images | Positive / confuser / background | Used for |
|---|---|---|---|---|---|
| train | subsets 2, 3, 5 | 3,000 | 1,611 | 2,010 / 660 / 330 | gradient updates |
| val | subset 1 | 400 | 216 | 268 / 88 / 44 | model selection while training |
| test | subset 4 | 400 | 254 | 268 / 88 / 44 | headline results, **only after** training |

Frames within one recording session are near-duplicates of each other: same rack, same camera, minutes
apart. Splitting randomly by image would put near-identical crops on both sides of the boundary and
inflate the result. Splitting by environment guarantees the test set differs in lighting, camera model
and rack geometry.

The train count histogram is `0:990, 1:705, 2:502, 3:402, 4:201, 5:100, 6:100` (the 0 bucket includes both
confuser and background crops).

**Discipline followed:** val was used during development, including for choosing which checkpoint to keep,
so its numbers are optimistic — every model scores about ten points lower on test. Test was rendered from
the stored recipe and evaluated once, after training was complete, and no configuration was changed in
response to it.

---

## 5. Fine-tuning

### 5.1 Method

LoRA applied with **QLoRA**: the base weights stay in 4-bit and only small low-rank adapters are
trained. The run used **Unsloth** for the patched, memory-efficient kernel path over the standard
Hugging Face trainer stack.

**Base checkpoint.** The standard (post-training-quantised) Gemma 12B for the earlier run, and the
**QAT (quantisation-aware trained)** variant for the v2 run reported here. v2 is served at **Q4**, the
same precision as the base model it is compared against.

**What was trained.** Language-model layers only — **attention and MLP projections**. In v2 the vision
tower (image encoder and projector) was **frozen**. An earlier fine-tune (v1) did include the vision side
and did not produce a better model; see `docs/EVALS_README.md` for that comparison and its caveats.

### 5.2 Hyper-parameters

Both runs used the same optimiser, adapter geometry and sequence length; they differ only in learning
rate, batch size and the number of optimisation steps.

| Setting | Fine-tune v1 | Fine-tune v2 (reported) |
|---|---|---|
| Base checkpoint | `google/gemma-4-12B-it` (standard) | `google/gemma-4-12B-it-qat-q4_0-unquantized` (QAT) |
| Method | QLoRA (Unsloth) | QLoRA (Unsloth) |
| Adapter rank `r` | 16 | 16 |
| Adapter alpha | 16 | 16 |
| LoRA dropout | 0.0 | 0.0 |
| Target modules | vision, language, attention, MLP | language, attention, MLP (**vision frozen**) |
| Optimiser | AdamW 8-bit | AdamW 8-bit |
| Learning rate | 1e-4 | 2e-4 |
| LR scheduler | Linear | Linear |
| Warm-up | ~2 steps (visible in the LR plot, peaking at step 3 of 60 / 80) | same |
| Weight decay | 0.001 | 0.001 |
| Per-device batch size | 1 | 4 |
| Gradient accumulation | 16 | 4 |
| Effective batch size | **16** | **16** |
| Optimisation steps | 60 | 80 |
| Training data presented | 960 samples ⇒ **0.32 epochs** over 3,000 crops | 1,280 samples ⇒ **0.43 epochs** over 3,000 crops |
| Context length | 2,048 tokens | 2,048 tokens |
| Precision of base weights | 4-bit (QLoRA) | 4-bit (QLoRA) |
| Served precision | **Q8** | **Q4** |
| Hardware | 1× RTX 5060 Ti, 16 GB | 1× RTX 5060 Ti, 16 GB (also serves inference) |

The effective batch size is therefore identical in both runs (`1×16` vs `4×4`, both 16 sequences per
update). v2 traded per-device batch size for a doubled learning rate, which is the more efficient use of a
16 GB card: fewer sequential micro-steps per update, and four images per forward pass.

> **Unconfirmed detail:** the 1e-4 → 2e-4 change is described here as deliberate. If instead the learning
> rate was only retuned to compensate for the different batch configuration, say so in the report — it
> changes what the v1/v2 comparison can claim, and no run isolates learning rate from the QAT checkpoint.

### 5.3 Training dynamics

The dashboard plots are in `finetuning_results/`.

**Training loss.** Both runs show the same shape: a fast drop over the first ~10 steps from roughly 3.0
to below 0.6, then a long flat tail. The smoothed averages settle at 0.428 (v1) and 0.403 (v2). v2's
final logged step was 0.2467 and its smoothed value 0.109.

**Gradient norm.** Both runs produce one large spike early — to 171.8 in v1 (around step 8) and to ~90 in
v2 (around step 42) — and then settle to a low, noisy baseline (≈1.85 mean in v1, ≈2.16 in v2) with
smaller recurring excursions. No clipping was enabled; the optimiser absorbed these spikes without
divergence, but they are the most likely source of the run-to-run variability in the final weights.

**Token accounting.** The v1 dashboard reports 1,411,760 processed tokens over 60 steps × 16 sequences,
which is about 1,471 tokens per sample — consistent with a 640 px image, a short instruction and a
19-character answer inside a 2,048-token context. This confirms that a sample is nowhere near the
2,048-token limit, so the small per-device batch in v1 was a memory constraint.

**Learning rate.** The linear schedule is visible as a straight decline in both plots, from 1e-4 to
1.75e-6 (v1) and from 2e-4 to 2.6e-6 (v2), after a very short warm-up.

**Validation loss — and a discrepancy worth stating honestly.** v1's validation loss fell steeply from
1.38 to about 0.21 within the first ten steps and then stayed flat, which suggests the val set stopped
discriminating almost immediately. v2's validation loss is non-monotone: 0.1418 at step 8, rising to
0.1608 at step 23, falling to 0.1290 at 38 and 0.1093 at 53, back up to 0.1173 at 68, and 0.10532 at the
end. The lowest point in that curve is **step 80, the final step**, not step 60.

Recorded checkpoints for v2 were saved at steps 30 (logged loss 0.1071), 60 (0.0656) and 80 (0.2467). The
number beside each checkpoint is the training loss at that step, not the validation loss, so it is a
noisy selection signal: step 60 has the lowest training loss of the three, while step 80 has the lowest
validation loss. **The step-60 weights were the ones kept and served**, and every result in this report
refers to them; the step-80 checkpoint was not separately evaluated, so whether it is actually better is
an open question that a test-split comparison would settle.

### 5.4 Caveats on the training signal

1. **Both runs are far shorter than a full pass.** v2 presented 1,280 samples, about 0.43 of an epoch over
   the 3,000 training crops (v1: 960 samples, 0.32 epochs — fewer steps but a larger effective step). The
   flat training loss therefore reflects a small number of updates, not convergence in the usual sense.
2. **Checkpoint choice is weak evidence.** Three checkpoints, one validation point each, with a
   non-monotone curve: the ranking is not robust. A k-fold or multi-seed comparison would be needed to
   prefer one checkpoint confidently.
3. **Checkpoint selection was made on training/validation loss, not on the deployed metric.** Because test
   was never used for any choice, the reported test result remains unbiased; it is simply the result of one
   particular checkpoint, not necessarily the best of the run. Selecting on val *exact match* rather than
   val loss would be the better procedure next time.
4. **Single run per configuration.** No seed variance, so differences of a point or two between v1 and v2
   cannot be attributed to any single hyper-parameter.

### 5.5 Data handling at training time

Each sample is one image plus a short instruction and a one-object JSON answer. The answer vocabulary is
tiny — only `{"pallet_count": 0}` through `{"pallet_count": 6}` ever occur, at most 19 characters — so the
target sequence is a handful of tokens and the image token budget dominates every training example.
Images arrive at the rendered 640 px long side; at inference the reader downscales only if the crop
exceeds a 1,280 px maximum, which is a no-op for these crops, so train-time and test-time image sizes
match.

With a 2,048-token context, a single image plus prompt and answer fits comfortably, which is why the
per-device batch could be raised from 1 to 4 in v2 while keeping the effective batch at 16.

### 5.6 What the model was asked to learn, and what it plausibly learned

The instruction asks for a JSON object with one integer. Two behaviours are needed to satisfy it:

1. **format compliance** — emit exactly `{"pallet_count": n}` with no prose;
2. **visual counting** — decide whether the region holds pallets and how many.

Because the answer format is trivial and constant, most of the signal in training is (2). The class mix
puts 33% of the data on empty regions, which is why the largest measured change is the false-positive
rate on backgrounds and confusers rather than accuracy on crowded positives. That is a direct
consequence of the dataset design, not an accident of training.

---

## 6. Reproducing the dataset

```bash
# stage 1: plan (annotations only)
python -m data_prep.build_loco_dataset plan \
  --coco /path/to/loco/rgb/loco-all-v1.json \
  --out data_prep/data_out --seed 304

# stage 2: render crops from source images
python -m data_prep.build_loco_dataset render \
  --recipe data_prep/data_out/recipe.jsonl \
  --dataset-root dataset \
  --out data_prep/data_out \
  --splits train val test
```

The repository ships the finished plan (`data_prep/loco_recipe/`) and the rendered splits
(`data_prep/data_out/`), so the evals can be re-run without the raw LOCO images.

The test split is the one exception worth knowing about. Training and validation crops were rendered
during the initial build, but the test crops were rendered later, from the *same stored plan*, with
`--splits test`. Because the plan fixes every window coordinate in advance, this cannot change which crops
belong to the test set — it only cuts the JPEGs. The re-render was verified: 400 crops, 400 metadata rows,
400 images, all from subset-4, with 0 missing source images and 0 size mismatches.

---

## 7. Known limitations of the dataset

1. **Boxes may be incomplete.** The dataset card notes that LOCO annotations are not exhaustive, so some
   "background" crops can contain an unannotated pallet. This inflates the apparent error rate of every
   model on the 0-count classes.
2. **Crowded scenes are capped.** Counts stop at six; a region with eight pallets is discarded rather
   than relabelled. This matches the deployment (one pallet per slot) but not a dense aisle.
3. **Synthetic crops, real photographs.** Crops are cut from real LOCO frames, so they inherit real
   lighting and blur, but the framing is generated rather than produced by a calibrated camera.
4. **Single seed.** One planning seed and one rendered sample; no seed variance is reported.
5. **Upscaling.** Most crops were upscaled (median 1.67×) to reach 640 px, which can soften edges. The
   preflight and QA sheets exist partly to catch systematic problems from this.

---

## 8. Deployment on the target hardware

Both the fine-tuning and the inference server ran on the **same single RTX 5060 Ti (16 GB)**: training via
Unsloth QLoRA (v2 in 27 min 49 s, v1 in 1 h 4 min), and inference via `llama-server` serving the merged
model as GGUF. One card therefore covers the whole pipeline — training, evaluation and the live warehouse
reader — which is the practical argument for the 4-bit deployment target described in
`docs/EVALS_README.md`.

The cost is throughput: with a single card and no extra parallelism, `llama-server` is configured with a
small number of slots (`-np`), so a camera frame with four regions is read sequentially or in pairs
rather than all at once. `WARESIGHT_PARALLEL_READS` must not exceed the server's `-np`, and the measured
per-crop latency of about 1.7 s at four client workers reflects that shared card, not the model's compute
alone.
