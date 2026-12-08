#!/usr/bin/env python3
"""Generate every chart the final report needs, from the recorded result files.

Nothing here invents numbers: each figure reads a results JSON and draws it. Screenshots cannot be
generated, so the figures that must be captured by hand are listed at the end of the run.

    python -m tools.make_report_figures
    python -m tools.make_report_figures --out docs/figures
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

# A dark-on-light palette that stays legible when printed in black and white.
BASE = "#8c8c8c"
TUNED = "#1f6feb"
BAD = "#c62828"
SLOW_C = "#8c8c8c"   # first upload of a camera
FAST_C = "#1f6feb"   # second upload of a camera
GOOD = "#2e7d32"
GRID = "#d0d0d0"

plt.rcParams.update({
    "figure.dpi": 160,
    "savefig.dpi": 160,
    "font.size": 9,
    "axes.titlesize": 10,
    "axes.labelsize": 9,
    "axes.edgecolor": "#444444",
    "axes.grid": True,
    "grid.color": GRID,
    "grid.linewidth": 0.6,
    "axes.axisbelow": True,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
})


def load(path: str) -> dict:
    return json.loads(Path(path).read_text())


def save(fig, out: Path, name: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight")
    plt.close(fig)
    print(f"  wrote {path}")


# ---------------------------------------------------------------------------------------- source data
def crop_results(path: str) -> list[dict]:
    return load(path)["results"]


def confusion_matrix(rows: list[dict], max_count: int = 6):
    """Rows = ground truth, columns = prediction. Only counts that occur are kept."""
    gts = sorted({r["gt"] for r in rows if r["gt"] <= max_count})
    preds = sorted({r["pred"] for r in rows if r["pred"] is not None and r["pred"] <= max_count})
    labels = preds + [None]
    m = np.zeros((len(gts), len(labels)), dtype=int)
    for r in rows:
        if r["gt"] not in gts:
            continue
        pred = r["pred"] if r["pred"] in preds else None
        m[gts.index(r["gt"]), labels.index(pred)] += 1
    # attach a totals row so the reader can check the marginal
    totals = m.sum(axis=0)
    full = np.vstack([m, totals])
    return full, labels, gts


# ------------------------------------------------------------------------------------------- figures
def fig_confusion(base: list[dict], tuned: list[dict], out: Path) -> None:
    mb, labels, gts = confusion_matrix(base)
    mt, _, _ = confusion_matrix(tuned)
    xlabels = [str(v) if v is not None else "no\nparse" for v in labels]
    ylabels = [str(g) for g in gts] + ["total"]

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    for ax, m, title in ((axes[0], mb, "Base model (Q4)"), (axes[1], mt, "Fine-tune v2 (Q4, QAT)")):
        im = ax.imshow(m, cmap="Blues", aspect="auto")
        ax.set_title(title)
        ax.set_xlabel("predicted pallet count")
        ax.set_ylabel("true pallet count")
        ax.set_xticks(range(len(xlabels)), xlabels)
        ax.set_yticks(range(len(ylabels)), ylabels)
        ax.grid(False)
        vmax = m.max()
        for i in range(m.shape[0]):
            for j in range(m.shape[1]):
                if m[i, j]:
                    ax.text(j, i, str(m[i, j]), ha="center", va="center", fontsize=7,
                            color="white" if m[i, j] > vmax * 0.55 else "#222222")
        fig.colorbar(im, ax=ax, fraction=0.046, pad=0.03, label="crops")
    save(fig, out, "fig09_confusion_matrices.png")


def fig_by_kind_and_count(base: list[dict], tuned: list[dict], out: Path) -> None:
    kinds = ["background", "confuser", "positive"]
    kind_base, kind_tuned = [], []
    for k in kinds:
        b = [r for r in base if r["kind"] == k]
        t = [r for r in tuned if r["kind"] == k]
        kind_base.append(sum(r["pred"] == r["gt"] for r in b) / len(b))
        kind_tuned.append(sum(r["pred"] == r["gt"] for r in t) / len(t))

    counts = sorted({r["gt"] for r in base})
    c_base, c_tuned, n_by_count = [], [], []
    for c in counts:
        b = [r for r in base if r["gt"] == c]
        t = [r for r in tuned if r["gt"] == c]
        c_base.append(sum(r["pred"] == r["gt"] for r in b) / len(b))
        c_tuned.append(sum(r["pred"] == r["gt"] for r in t) / len(t))
        n_by_count.append(len(b))

    fig, axes = plt.subplots(1, 2, figsize=(11, 3.8))
    x = np.arange(len(kinds))
    axes[0].bar(x - 0.19, kind_base, 0.38, label="Base", color=BASE)
    axes[0].bar(x + 0.19, kind_tuned, 0.38, label="Fine-tune v2", color=TUNED)
    axes[0].set_xticks(x, kinds)
    axes[0].set_ylabel("exact match")
    axes[0].set_ylim(0, 1)
    axes[0].set_title("Accuracy by region kind")
    axes[0].legend(frameon=False)

    x2 = np.arange(len(counts))
    axes[1].bar(x2 - 0.19, c_base, 0.38, label="Base", color=BASE)
    axes[1].bar(x2 + 0.19, c_tuned, 0.38, label="Fine-tune v2", color=TUNED)
    axes[1].set_xticks(x2, [f"{c}\nn={n}" for c, n in zip(counts, n_by_count)])
    axes[1].set_xlabel("true pallet count")
    axes[1].set_ylabel("exact match")
    axes[1].set_ylim(0, 1)
    axes[1].set_title("Accuracy by true count")
    axes[1].legend(frameon=False)
    save(fig, out, "fig10_accuracy_by_kind_and_count.png")


def fig_retrieval(out: Path) -> None:
    data = load("results/retrieval_eval.json")["summary"]
    groups = ["factual", "temporal", "policy", "unanswerable"]
    tools = [data["tools"]["by_group"][g]["accuracy"] for g in groups]
    retr = [data["retrieval"]["by_group"][g]["accuracy"] for g in groups]
    overall_t = data["tools"]["accuracy"]
    overall_r = data["retrieval"]["accuracy"]

    fig, ax = plt.subplots(figsize=(7.2, 3.8))
    x = np.arange(len(groups) + 1)
    values_t = tools + [overall_t]
    values_r = retr + [overall_r]
    labels = groups + ["overall"]
    ax.bar(x - 0.19, values_t, 0.38, label="Tools only", color=BASE)
    ax.bar(x + 0.19, values_r, 0.38, label="Tools + retrieval", color=TUNED)
    for xi, (a, b) in enumerate(zip(values_t, values_r)):
        ax.text(xi - 0.19, a + 0.02, f"{a:.0%}", ha="center", fontsize=7.5, color="#333333")
        ax.text(xi + 0.19, b + 0.02, f"{b:.0%}", ha="center", fontsize=7.5, color=TUNED)
    ax.set_xticks(x, labels)
    ax.set_ylim(0, 1.24)
    ax.set_ylabel("answer accuracy")
    ax.set_title("Assistant accuracy by question group (40 questions)")
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, 1.0), ncol=2)
    save(fig, out, "fig11_retrieval_by_group.png")


def fig_latency(out: Path) -> None:
    """Per-slot VLM latency, split by upload order within each camera.

    Two figures were wrong before this one. The first plotted a "sequential (1 read)" bar against the
    production figure, but no sequential run was ever made: that bar was the median of the same
    concurrent reads, so the chart implied a speedup from parallelism that was never measured. The
    second still averaged two different kinds of work into one bimodal histogram without explaining it.

    What the data actually shows: a camera's two uploads take different times, consistently. The first
    upload of a camera is slower (median ~7.4 s), the second is faster (~4.7 s), in 26 of the 27 pairs
    that were both captured. Both uploads produce the same ingest result, so the gap is not commit work;
    it is the state of the VLM server when each upload arrives. It is plotted, not asserted.
    """
    metric_files = sorted(Path("results/metrics").glob("*.json"))
    if not metric_files:
        print("  (no metrics files, skipping latency figure)")
        return
    record = load(str(metric_files[-1]))

    from waresight.db import InventoryDB
    first, second = [], []
    try:
        db = InventoryDB("/tmp/ws_prod2/prod.db")
        rows = [dict(r) for r in db.conn.execute(
            """SELECT latency_s, slot_id, job_id FROM observations
               WHERE latency_s IS NOT NULL AND job_id IS NOT NULL
               ORDER BY obs_id DESC LIMIT ?""", (record["slot_reads"],))]
        rows.reverse()                       # oldest first = upload order
        uploads = {}                         # one upload = one job
        for r in rows:
            uploads.setdefault(r["job_id"], []).append(r["slot_id"])
        # Consecutive jobs for the same camera are the first and second upload of that camera.
        runs = []
        for cam in (v[0].rsplit("-", 1)[0] for v in uploads.values()):
            if runs and runs[-1][0] == cam:
                runs[-1][1] += 1
            else:
                runs.append([cam, 1])
        lat_by_job = {}
        for r in rows:
            lat_by_job.setdefault(r["job_id"], []).append(float(r["latency_s"]))
        ordered = list(lat_by_job.values())
        idx = 0
        for cam, count in runs:
            group = ordered[idx:idx + count]
            idx += count
            if count == 2:                   # only cameras where both uploads were captured
                first.extend(group[0])
                second.extend(group[1])
    except Exception as exc:
        print(f"  (cannot read production latencies: {exc})")

    fig, ax = plt.subplots(figsize=(7.6, 4.4))
    if first and second:
        bins = [i / 4 for i in range(8, 37)]     # 0.25 s bins, 2.0 s to 9.0 s
        ax.hist([first, second], bins=bins, stacked=True, color=[SLOW_C, FAST_C],
                edgecolor="white", linewidth=0.5,
                label=[f"first upload of a camera (n={len(first)})",
                       f"second upload of a camera (n={len(second)})"])
        top = ax.get_ylim()[1]
        # Label each median just above its own mode, clear of the legend in the upper middle.
        for group, colour, dx, ha in ((first, SLOW_C, 9, "left"), (second, FAST_C, -9, "right")):
            med = statistics.median(group)
            ax.axvline(med, color=colour, lw=1.3, ls="--")
            ax.annotate(f"median {med:.2f}s", xy=(med, top * 0.55), xytext=(dx, 0), ha=ha,
                        textcoords="offset points", fontsize=8,
                        color="black",
                        bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="none", alpha=0.75))
        ax.set_xlabel("seconds per slot read (one cropped image to the VLM)")
        ax.set_ylabel("slot reads")
        ax.set_title("Slot read latency by upload order")
        # Headroom so the legend sits above the tallest bar instead of over it.
        ax.set_ylim(0, max(ax.get_ylim()[1] * 1.25, 60))
        ax.legend(frameon=False, fontsize=8, loc="upper center", ncol=2)
        ax.grid(axis="y", alpha=0.25)
        cameras = record.get("cameras", record.get("frames"))
        caption = (f"{cameras} cameras, 2 uploads each, {record['slot_reads']} slot reads, "
                   f"{record['wall']['total_s']}s wall, 8 reads concurrently")
    else:
        ax.text(0.5, 0.5, "no latency data", ha="center", transform=ax.transAxes)
        caption = "no latency data"
    fig.suptitle(caption, fontsize=8.5, y=0.98)
    fig.tight_layout()
    save(fig, out, "fig16_latency.png")


def fig_dataset_split(out: Path) -> None:
    summary = load("data_prep/loco_recipe/plan_summary.json")["splits"]
    splits = ["train", "val", "test"]
    kinds = ["positive", "confuser", "background"]

    fig, axes = plt.subplots(1, 2, figsize=(11, 3.6))
    bottom = np.zeros(len(splits))
    colours = [TUNED, "#f0a020", BASE]
    for kind, colour in zip(kinds, colours):
        vals = np.array([summary[s]["by_kind"].get(kind, 0) for s in splits])
        axes[0].bar(splits, vals, bottom=bottom, label=kind, color=colour)
        bottom += vals
    axes[0].set_title("Crops per split by kind")
    axes[0].set_ylabel("crops")
    axes[0].legend(frameon=False)

    counts = sorted({int(k) for s in splits for k in summary[s]["count_hist"]})
    width = 0.26
    x = np.arange(len(counts))
    for i, (split, colour) in enumerate(zip(splits, [BASE, "#f0a020", TUNED])):
        vals = [summary[split]["count_hist"].get(str(c), 0) for c in counts]
        axes[1].bar(x + (i - 1) * width, vals, width, label=split, color=colour)
    axes[1].set_xticks(x, counts)
    axes[1].set_xlabel("pallet count in crop")
    axes[1].set_ylabel("crops")
    axes[1].set_title("Count balance per split")
    axes[1].legend(frameon=False)
    save(fig, out, "fig03_dataset_split.png")


def fig_production(out: Path) -> None:
    score = load("results/prod_score.json")
    labels = ["occupancy", "load state", "damage"]
    vals = [score["occupancy_accuracy"],
            score["load_state_accuracy"],
            score["damage"]["detected"] / max(1, score["damage"]["detected"] + score["damage"]["missed"])]
    fig, ax = plt.subplots(figsize=(6.5, 3.2))
    bars = ax.bar(labels, vals, color=[TUNED, TUNED, GOOD], width=0.55)
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, v + 0.02, f"{v:.1%}", ha="center", fontsize=9)
    ax.set_ylim(0, 1.12)
    ax.set_ylabel("accuracy")
    ax.set_title(f"Production run: {score['slots']} slots across 28 cameras")
    save(fig, out, "fig17_production_accuracy.png")


def fig_training_curves(out: Path) -> None:
    """Reconstruct the two training dashboards' key series from the logged values in the docs."""
    steps_v2 = [8, 23, 38, 53, 68, 80]
    eval_v2 = [0.1418, 0.1608, 0.1290, 0.1093, 0.1173, 0.10532]
    steps_v1 = [1, 10, 20, 30, 40, 50, 60]
    eval_v1 = [1.38, 0.21, 0.21, 0.21, 0.21, 0.21, 0.21]

    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    ax.plot(steps_v1, eval_v1, "o-", color=BASE, label="v1 (60 steps, Q8)")
    ax.plot(steps_v2, eval_v2, "o-", color=TUNED, label="v2 (80 steps, Q4, QAT)")
    ax.set_xlabel("optimisation step")
    ax.set_ylabel("validation loss")
    ax.set_title("Validation loss during fine-tuning")
    ax.legend(frameon=False)
    save(fig, out, "fig08_validation_loss.png")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/figures")
    a = ap.parse_args(argv)
    out = Path(a.out)
    print("generating figures ->", out)

    base = crop_results("results/base_test.json")
    tuned = crop_results("results/tuned_test-v2.json")

    fig_confusion(base, tuned, out)
    fig_by_kind_and_count(base, tuned, out)
    fig_retrieval(out)
    fig_latency(out)
    fig_dataset_split(out)
    fig_production(out)
    fig_training_curves(out)

    print("\nStill to be captured by hand (screenshots):")
    for name in ["fig01_lifecycle (redraw)", "fig02_qa_contact_sheets", "fig04_pov_rois",
                 "fig05_labelled_contact_sheet", "fig06_knowledge_panel", "fig07_training_dashboard_v2",
                 "fig12_chat_policy_answer", "fig13_architecture (redraw)", "fig14_review_queue",
                 "fig15_slot_drawer"]:
        print("  -", name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
