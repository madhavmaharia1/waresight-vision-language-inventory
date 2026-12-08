# Report paragraphs: evaluation of base vs fine-tuned Gemma 12B

Drop-in text for the assignment report. Numbers are from the held-out test split and match
`docs/EVALS_README.md`. Adjust the section numbering to fit your document.

---

## X.1 Evaluation setup

The perception task was evaluated in isolation from the rest of the system, because the model is only
ever asked one question: how many pallets are in an already-cropped rack region. The region itself is
produced by the warehouse software from a calibrated camera; slot identity is never delegated to the
model. A dedicated evaluation set was therefore built from the public LOCO dataset, in which each sample
is a 640-pixel crop around an annotated pallet group, labelled with its exact pallet count. Crops were
classified into three kinds: *positive* regions containing one to six pallets, *confuser* regions
containing stillages, plastic crates, cages or pallet trucks which must be counted as zero, and
*background* regions of racking, aisle or floor with nothing annotated. A model that simply always
answered "one" would score 33%, and a model that learned the answer distribution without looking at the
image would score 21.7%; these baselines are reported with every result. The split was made by capture
environment rather than by image, so frames from the same recording session cannot leak between training
and evaluation: training used environments 2, 3 and 5 (3,000 crops), validation used environment 1
(400 crops), and the results below come from the held-out test environment 4 (400 crops), which neither
model had seen. Both models were evaluated on exactly the same 400 crops, with reasoning disabled,
temperature zero and a single request per image, and replies were parsed strictly, with any
unparseable reply counted as incorrect rather than discarded.

## X.2 Models compared and the quantisation question

Because a 12-billion-parameter model must run on a single consumer GPU, the deployment target is a
4-bit quantised model, so the practical question is not whether fine-tuning helps at full precision but
whether it survives quantisation. The base model was quantised after training and served at 4 bits
(denoted Q4). The fine-tuned model assessed here was built on the quantisation-aware trained (QAT)
variant of the same base model, in which quantisation noise is simulated during training, fine-tuned
with LoRA, and served at the same Q4 precision; its weights are therefore expected to tolerate 4-bit
storage and arithmetic better than a conventionally quantised model. For context, an earlier
fine-tune built on the standard base model and served at 8 bits (Q8) is also referenced. The central
hypothesis tested by this comparison is that much of the improvement comes from QAT preserving the part of
the model that converts a visual impression into a correct JSON count, rather than from the fine-tuning
recipe alone.

## X.3 Results

On the 400 held-out test crops the base model reached 34.75% exact-match accuracy (95% confidence
interval 30.25–39.50%) with a mean absolute error of 1.11 pallets, while the fine-tuned QAT model reached
48.75% (95% CI 43.75–53.75%) with a mean absolute error of 0.83 pallets, and both parsed every reply
successfully. Although the two individual confidence intervals overlap, the paired design resolves the
difference: because both models answered identical images, McNemar's exact test can be applied to the
discordant cases, and the fine-tune answered 82 crops correctly that the base model got wrong while
losing only 26, giving p < 10⁻⁴. The paired mean improvement in absolute error was 0.28 pallets, with a
bootstrap 95% confidence interval of 0.16 to 0.42 that excludes zero. The improvement is therefore both
statistically significant and, at roughly one pallet of error removed every four images, practically
meaningful for a review-triage workflow.

## X.4 Where the improvement comes from

The aggregate accuracy conceals an important structural change. The base model was not merely
inaccurate but systematically biased upward, with a mean signed error of +0.48 pallets: it over-counted
on 187 of 400 crops, produced counts three or more pallets above the truth on 24, and occasionally
returned 10 or 12 for an entirely empty region. The fine-tuned model removed that bias, with a mean
signed error of exactly zero, over-counts falling to 114, large over-counts to 9, and the false-positive
rate on empty regions dropping from 76% to 33%. It did so at the cost of missing more genuine pallets
(21 rather than 11), which is the correct asymmetry for this application: a phantom occupancy corrupts
the ledger and dispatches staff to an empty location, whereas a missed pallet is simply re-read on the
next frame and only enters the ledger once two consecutive readings agree.

Breaking accuracy down by region kind shows that the gain is concentrated where it matters and is not
uniform. Exact match rose from 31.8% to 79.5% on background regions and from 20.5% to 60.2% on confuser
regions, while on positive regions containing genuine pallets the two models were identical at 39.9%
each, although the two models gave the same answer on only 187 of those 268 crops, so the agreement in
accuracy is not agreement in behaviour. The fine-tune therefore did not learn to count better; it learned
to stop counting racking and stillages. This pattern is consistent with the quantisation explanation: post-training 4-bit quantisation
of a large model is known to produce exactly this failure signature, confident spurious detections with a
long error tail, whereas a quantisation-aware-trained checkpoint does not drift in the same way. On the
counts that dominate the deployed layout, where each camera region holds a single pallet, the improvement
is largest: on the 226 crops whose true count is zero or one, exact match rose from 34.5% to 62.4%, and
the number of empty regions correctly called empty doubled from 32 to 88.

## X.5 Comparison with the earlier fine-tune and the limits of the evidence

An earlier fine-tune built on the standard base model and served at 8 bits reached 41.00% exact match with
a mean absolute error of 0.95 and a persistent upward bias of +0.40, and its positive-class accuracy was
actually worse than the base model's (35.1% versus 39.9%). The QAT-based fine-tune therefore matches or
exceeds a more precise deployment of a differently grounded fine-tune while running at half the
precision, which supports the decision to deploy on the QAT checkpoint at 4 bits. Two caveats must be
stated. First, the earlier and current fine-tunes differ in two respects, the base checkpoint (standard
versus QAT) and the fine-tuning recipe, and they were served at different bit-widths, so this comparison
does not isolate QAT on its own; the clean control, which was not run, would be the QAT base without
fine-tuning at 4 bits, and the current fine-tune at 8 bits, to separate the effect of QAT from that of the
second training recipe. Second, the evaluation is small and environment-specific: 400 crops from a single
unseen warehouse give an interval of roughly five percentage points, the high-count rows contain only
thirteen items each, and LOCO bounding boxes are not exhaustive, so some nominally empty regions contain
unannotated pallets. Multi-pallet counting also remains unsolved for every model examined, with exact
match between 26% and 41% at four or more pallets and zero at five, although this matters little for the
deployed configuration, where the task reduces to a binary occupancy decision.

## X.6 Conclusion

The QAT-based fine-tune served at 4 bits is the strongest model evaluated: it raises exact-match accuracy
on unseen warehouse imagery from 34.75% to 48.75% (McNemar p < 10⁻⁴), cuts mean absolute error by 0.28
pallets, eliminates the base model's systematic over-counting, and roughly doubles the correctness of the
occupancy decision that the deployed system depends on, while running at the same 4-bit precision. It
does not improve multi-pallet counting and still misreads about a third of empty regions, so the
human-in-the-loop review queue and the two-consecutive-readings debounce remain necessary. The evidence
supports deploying the quantisation-aware checkpoint at Q4, with the caveat that QAT and the revised
training recipe were changed together and would need a dedicated ablation to be separated.

---

## Short abstract-length summary (if you need one)

> A 12-billion-parameter vision-language model was fine-tuned on quantisation-aware-trained weights and
> served at 4-bit precision to count pallets in warehouse rack crops. On 400 crops from an unseen capture
> environment it raised exact-match accuracy from 34.75% to 48.75% over a 4-bit post-training-quantised
> base model (McNemar exact p < 10⁻⁴; 82 crops gained against 26 lost) and reduced mean absolute error
> from 1.11 to 0.83 pallets (paired 95% CI 0.16–0.42), while eliminating the base model's systematic
> over-counting (mean signed error +0.48 to 0.00) and halving its false-positive rate on empty regions.
> The gain is concentrated in rejecting stillages and empty racking rather than in multi-pallet counting,
> which is the correct trade for an application where phantom occupancy is more costly than a missed
> pallet.
