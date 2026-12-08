# Report paragraphs: training procedure

Drop-in text for the assignment report. Every figure is derived from `data_prep/` (dataset) and
`finetuning_results/` (training dashboards). Cross-references to evaluation numbers point at
`docs/EVALS_README.md` and `docs/REPORT_EVAL_PARAGRAPHS.md`.

---

## Y.1 Building the fine-tuning set

Because the deployed system never asks the model to locate a pallet — the warehouse software cuts each
pallet region from a calibrated camera feed and the database, not the model, knows which slot that region
belongs to — the model only has to count the pallets inside one ready-made crop. Training data was
therefore constructed rather than collected, from the public LOCO dataset, in a two-stage builder that
converts annotations into crops labelled with an exact integer count. A pallet was counted when at least
60% of its annotated box fell inside a candidate window, and any window in which a pallet fell between 15%
and 60% inside, or in which a counted pallet was smaller than 2% of the crop area, was rejected
outright rather than assigned an uncertain label, on the principle that a noisy label teaches the model
to guess. Windows containing zero pallets were labelled zero for two distinct reasons: confuser crops,
anchored on small load carriers, stillages, pallet trucks or forklifts, which the model must explicitly
learn not to count, and background crops placed at random on racking, aisle or floor. The resulting mix
was 67% positive, 22% confuser and 11% background, and within positives the count distribution was
quota-sampled towards a balanced mix of one to six pallets (weights 0.35, 0.25, 0.20, 0.10, 0.05, 0.05)
because the raw corpus is dominated by crowded scenes and unweighted sampling would have taught the model
to answer "many" regardless of the image. Crops were rendered at a 640-pixel long side from real frames,
giving 3,000 training crops from capture environments 2, 3 and 5, 400 validation crops from environment 1,
and 400 test crops from environment 4; the split is by environment rather than by image because frames
within one session are near-duplicates, and it is this split that makes the test result a fair test on
unseen warehouse imagery. Every rejected window was counted by reason (35,153 for a pallet cut by the
window edge, 18,067 for a tiny pallet, and so on), so the label set is auditable, and per-crop metadata
recording class, source and true count was retained so results could later be broken down by region kind.

## Y.2 Training configuration

Both fine-tunes used QLoRA with Unsloth, training small low-rank adapters (r = 16, alpha = 16, dropout 0.0)
on a 4-bit base model, with AdamW 8-bit, a linear learning-rate schedule, weight decay 0.001 and a
2,048-token context. The two runs differ in three respects. The first was trained on the standard
`google/gemma-4-12B-it` checkpoint with the vision tower, attention and MLP modules all adapting, at a
learning rate of 1e-4, a per-device batch of one and 16 gradient-accumulation steps for 60 optimisation
steps. The second, reported here, was trained on the quantisation-aware-trained checkpoint
(`gemma-4-12B-it-qat-q4_0-unquantized`), adapted only the language-model attention and MLP projections with
the vision tower frozen, and used a doubled learning rate of 2e-4 with a per-device batch of four and
four accumulation steps for 80 optimisation steps. The effective batch size is identical in both runs (16
sequences per update), so the change in batch geometry is a hardware optimisation rather than a change in
optimisation dynamics: four images per forward pass uses a 16 GB card more efficiently than sixteen
sequential micro-steps. Both runs were carried out on a single RTX 5060 Ti with 16 GB of memory, which is
also the card that serves the model in inference, and the second run completed in 27 minutes 49 seconds
against 1 hour 4 minutes for the first.

Scale is important when interpreting these runs. At an effective batch size of 16, 80 optimisation steps
present about 1,280 samples, roughly 0.43 of an epoch over the 3,000 training crops, while the earlier run
presented 960 samples, about 0.32 of an epoch: fewer optimiser updates, but each one averaged over the same
number of sequences. Both models are therefore adapted rather than fully trained, which is consistent with
the modest accuracy achieved on the task and with the fact that their failure modes are dominated by one
specific error rather than by broad degradation.

## Y.3 Training dynamics

The training dashboards (`finetuning_results/`) show the same overall shape in both runs: a rapid fall in
training loss over roughly the first ten steps, from about 3.0 to below 0.6, followed by a long flat tail,
with smoothed averages settling at 0.428 for the first run and 0.403 for the second. The gradient norm
shows a single large early excursion in each run, to 171.8 in the first and to roughly 90 in the second,
after which it settles around 1.85 and 2.16 respectively with smaller recurring spikes; no gradient
clipping was enabled, and the optimiser absorbed these excursions without divergence, though they are the
most plausible source of run-to-run variation in the final weights. The linear schedule is visible as a
straight decline from 1e-4 to 1.75e-6 and from 2e-4 to 2.6e-6 respectively, after a very short warm-up of
about two steps. Validation loss behaved differently between the two runs: in the first it collapsed from
1.38 to about 0.21 within ten steps and then remained flat, indicating that the validation set stopped
discriminating almost immediately, whereas in the second it was non-monotone, at 0.1418 by step 8, rising
to 0.1608 by step 23, falling to 0.1290 and 0.1093 by steps 38 and 53, rising again to 0.1173 at step 68
and ending at 0.10532. Three checkpoints were retained for the second run, at steps 30, 60 and 80, with
logged training losses of 0.1071, 0.0656 and 0.2467; the step-60 weights were kept and served. This is a
weak selection signal, since the number beside each checkpoint is the training loss at that step rather
than the validation metric, and the checkpoint with the lowest validation loss is in fact the final one at
step 80. Because the test split was never consulted during development, the reported evaluation remains
unbiased, but it describes one particular checkpoint and not necessarily the best of the run; selecting on
validation exact match, and evaluating the step-80 weights, would be the natural next step.

---

## Short summary paragraph (if one is needed)

> The fine-tuning set was built from LOCO by cutting count-labelled crops with a conservative labelling
> rule, a deliberate 67/22/11 positive–confuser–background mix, and count quotas that compensate for the
> corpus's bias towards crowded scenes, then split by capture environment into 3,000 training, 400
> validation and 400 held-out test crops. Two QLoRA adapters (r = 16, alpha = 16, dropout 0, AdamW 8-bit,
> linear schedule, weight decay 0.001, context 2,048, effective batch 16) were trained on a single 16 GB
> RTX 5060 Ti, which also serves inference: an earlier run on the standard checkpoint at 1e-4 with the
> vision tower adapted, and the reported run on the QAT checkpoint at 2e-4 with the vision tower frozen.
> Training loss fell from roughly 3.0 to a flat tail around 0.4 within ten steps in both runs, with a
> single large early gradient-norm spike and no clipping; the reported run presented only 0.21 epochs of
> data in 80 steps, and its retained checkpoint was chosen on an ambiguous signal, so the adapters are best
> described as short adaptations rather than converged models.
