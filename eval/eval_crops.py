#!/usr/bin/env python3
"""Score a vision model on the rendered LOCO crops (val.jsonl / test.jsonl from build_loco_dataset.py).

Works against any OpenAI-compatible server (llama-server, vLLM, Unsloth Studio API...). Run it once for the
base model and once for the tuned one, then compare the two result files.

  python -m eval.eval_crops run --data-dir data_out --split val --base-url http://localhost:8080/v1 \\
         --model gemma-4-12b-it --name base --out results/base_val.json
  python -m eval.eval_crops run ... --name tuned --out results/tuned_val.json
  python -m eval.eval_crops compare results/base_val.json results/tuned_val.json

The summary always prints three dumb baselines (always-0, majority class, guess-from-prior). A fine-tuned model that
does not clearly beat them has learned the answer format, not the visual task.
"""
from __future__ import annotations

import argparse
import base64
import os
import json
import math
import random
import re
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
_COUNT = re.compile(r'"pallet_count"\s*:\s*(-?\d+)')
# A sentence that actually reports the count, not reasoning like "I count 3 visible pallets but two are cut off".
_CONCLUSION = re.compile(
    r"\b(?:there are|there is|i (?:can )?see|final(?:ly)?|answer|total(?: of)?)\b[^.\n]{0,40}?"
    r"\b(\d+)\s+pallets?\b", re.IGNORECASE)


def parse_count(text: str):
    """Return the integer pallet_count in a model reply, or None. Tolerates fences, prose and reasoning blocks."""
    text = _THINK.sub("", text or "")
    try:
        start, end = text.index("{"), text.rindex("}")
        obj = json.loads(text[start : end + 1])
        v = obj.get("pallet_count")
        if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
            return v
    except (ValueError, json.JSONDecodeError, AttributeError):
        pass
    m = _COUNT.search(text)
    if m and int(m.group(1)) >= 0:
        return int(m.group(1))
    conclusions = [int(m.group(1)) for m in _CONCLUSION.finditer(text)]
    return conclusions[-1] if conclusions else None


def load_rows(data_dir: str, split: str, limit: int = 0, seed: int = 304) -> list[dict]:
    d = Path(data_dir)
    source = d / f"{split}.jsonl"
    if not source.exists():
        available = sorted(p.stem for p in d.glob("*.jsonl") if not p.stem.endswith("_meta"))
        hint = ""
        if split not in available:
            hint = (f" Render it first: python -m data_prep.build_loco_dataset render "
                    f"--dataset-root <folder with subset-1..subset-5> --recipe {d}/recipe.jsonl "
                    f"--out {d} --splits {split}")
        sys.exit(f"No {split}.jsonl in {d}. Splits present: {', '.join(available) or 'none'}.{hint}")
    meta = {}
    mp = d / f"{split}_meta.jsonl"
    if mp.exists():
        for line in open(mp):
            m = json.loads(line)
            meta[m["id"]] = m
    rows = []
    for line in open(d / f"{split}.jsonl"):
        r = json.loads(line)
        rows.append({"id": r["id"], "path": str(d / r["image"]), "instruction": r["instruction"],
                     "gt": json.loads(r["output"])["pallet_count"], "kind": meta.get(r["id"], {}).get("kind", "?"),
                     "subset": meta.get(r["id"], {}).get("subset", "?")})
    if limit:
        random.Random(seed).shuffle(rows)
        rows = rows[:limit]
    return rows


def data_url(path: str) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(Path(path).read_bytes()).decode()


def ask(client, model, row, extra_body, max_tokens):
    msgs = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": data_url(row["path"])}},
                                         {"type": "text", "text": row["instruction"]}]}]
    kw = dict(model=model, messages=msgs, temperature=0.0, max_tokens=max_tokens)
    if extra_body:
        kw["extra_body"] = extra_body
    t0 = time.perf_counter()
    try:
        choice = client.chat.completions.create(**kw).choices[0]
        raw = choice.message.content or ""
        err = None
        finish = choice.finish_reason
    except Exception as e:  # keep going, count it as a failure
        raw, err, finish = "", f"{type(e).__name__}: {e}", None
    pred = parse_count(raw)
    if err is None and pred is None and finish == "length":
        err = (f"empty content (finish_reason=length): the model used the whole max_tokens budget "
               f"({max_tokens}) before answering. Thinking models do this when reasoning is not "
               f"disabled; use --extra-body '{{\"chat_template_kwargs\": {{\"enable_thinking\": false}}}}' "
               f"or raise --max-tokens.")
    return {"id": row["id"], "gt": row["gt"], "kind": row["kind"], "subset": row["subset"], "raw": raw[:300],
            "pred": pred, "latency_s": round(time.perf_counter() - t0, 3), "error": err}


def hint(err: str, served=None) -> str:
    e = err or ""
    if "401" in e or "403" in e or "nauthorized" in e or "api key" in e.lower():
        return "The server wants an API key. Create one in the server (Unsloth Studio: its API page) and pass --api-key <key>."
    if "404" in e or "not found" in e.lower():
        return f"The server does not serve that model name. Served ids: {served or 'unknown (could not list)'}. Pass one with --model."
    if "Connection" in e or "connect" in e.lower():
        return "Cannot reach the server. Check --base-url (including /v1) and that the server is running."
    if "400" in e or "422" in e:
        return "The server rejected the request. Common causes: image input unsupported, vision projector not loaded, or the model is not a vision model."
    if "finish_reason=length" in e:
        return ("The model ran out of output tokens before answering. Disable reasoning with "
                "--extra-body '{\"chat_template_kwargs\": {\"enable_thinking\": false}}' or raise --max-tokens.")
    return "See the error text above."


def run_eval(client, model, rows, extra_body=None, workers=1, max_tokens=64):
    if workers > 1:
        with ThreadPoolExecutor(workers) as ex:
            return list(ex.map(lambda r: ask(client, model, r, extra_body, max_tokens), rows))
    out = []
    for i, r in enumerate(rows, 1):
        out.append(ask(client, model, r, extra_body, max_tokens))
        if i % 25 == 0:
            print(f"  {i}/{len(rows)}")
    return out


# ---------------------------------------------------------------------------------------- metrics
def score(results: list[dict]) -> dict:
    """A failed or unparseable reply counts as wrong (it is never silently dropped)."""
    n = len(results)
    ok = [r for r in results if r["pred"] is not None]
    exact = [1 if r["pred"] == r["gt"] else 0 for r in results]
    abs_err = [abs(r["pred"] - r["gt"]) if r["pred"] is not None else max(r["gt"], 3) for r in results]
    tp = sum(1 for r in ok if r["pred"] > 0 and r["gt"] > 0)
    fp = sum(1 for r in ok if r["pred"] > 0 and r["gt"] == 0)
    fn = sum(1 for r in results if r["gt"] > 0 and (r["pred"] is None or r["pred"] == 0))
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    gts = [r["gt"] for r in results]
    freq = Counter(gts)
    prior = {k: v / n for k, v in freq.items()}
    major = freq.most_common(1)[0][0]
    out = {
        "n": n, "parse_failures": n - len(ok),
        "exact_match": round(sum(exact) / n, 4),
        "within_1": round(sum(1 for e in abs_err if e <= 1) / n, 4),
        "mae": round(statistics.mean(abs_err), 4),
        "mean_signed_error": round(statistics.mean([r["pred"] - r["gt"] for r in ok]), 4) if ok else None,
        "presence_precision": round(prec, 4), "presence_recall": round(rec, 4),
        "presence_f1": round(2 * prec * rec / (prec + rec), 4) if prec + rec else 0.0,
        "median_latency_s": round(statistics.median(r["latency_s"] for r in results), 3),
        "baselines": {
            "always_0_exact": round(freq.get(0, 0) / n, 4),
            "majority_class": major, "majority_exact": round(freq[major] / n, 4),
            "guess_from_prior_exact": round(sum(p * p for p in prior.values()), 4),
        },
    }
    out["by_kind"] = {}
    for kind in sorted({r["kind"] for r in results}):
        sub = [r for r in results if r["kind"] == kind]
        out["by_kind"][kind] = {"n": len(sub), "exact_match": round(sum(1 for r in sub if r["pred"] == r["gt"]) / len(sub), 4)}
    conf = Counter((r["gt"], r["pred"]) for r in results)
    out["confusion_gt_pred"] = {f"{g}->{p}": c for (g, p), c in sorted(conf.items(), key=lambda kv: (kv[0][0], -1 if kv[0][1] is None else kv[0][1]))}
    return out


def bootstrap_ci(values, n_boot=2000, seed=304, alpha=0.05):
    rng = random.Random(seed)
    k = len(values)
    stats = sorted(statistics.mean(values[rng.randrange(k)] for _ in range(k)) for _ in range(n_boot))
    return round(stats[int(alpha / 2 * n_boot)], 4), round(stats[int((1 - alpha / 2) * n_boot) - 1], 4)


def mcnemar_exact(b01: int, b10: int) -> float:
    """Two-sided exact binomial p-value for discordant pairs (no scipy needed)."""
    n = b01 + b10
    if n == 0:
        return 1.0
    k = min(b01, b10)
    p = sum(math.comb(n, i) for i in range(0, k + 1)) / 2**n
    return min(1.0, 2 * p)


def compare(a: dict, b: dict) -> dict:
    ra = {r["id"]: r for r in a["results"]}
    rb = {r["id"]: r for r in b["results"]}
    ids = sorted(set(ra) & set(rb))
    ea = [1 if ra[i]["pred"] == ra[i]["gt"] else 0 for i in ids]
    eb = [1 if rb[i]["pred"] == rb[i]["gt"] else 0 for i in ids]
    b01 = sum(1 for x, y in zip(ea, eb) if x == 0 and y == 1)   # only B right
    b10 = sum(1 for x, y in zip(ea, eb) if x == 1 and y == 0)   # only A right
    err = lambda r: abs(r["pred"] - r["gt"]) if r["pred"] is not None else max(r["gt"], 3)
    diff = [err(ra[i]) - err(rb[i]) for i in ids]               # positive = B better
    return {"n_paired": len(ids), "A": a["name"], "B": b["name"],
            "exact_A": round(sum(ea) / len(ids), 4), "exact_B": round(sum(eb) / len(ids), 4),
            "only_B_right": b01, "only_A_right": b10, "mcnemar_exact_p": round(mcnemar_exact(b01, b10), 5),
            "mae_improvement_B_over_A": round(statistics.mean(diff), 4), "mae_improvement_ci95": bootstrap_ci(diff)}


# ---------------------------------------------------------------------------------------- cli
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--data-dir", required=True)
    r.add_argument("--split", default="val", choices=["train", "val", "test"])
    r.add_argument("--base-url", required=True)
    r.add_argument("--model", required=True)
    r.add_argument("--api-key", default="", help="or set EVAL_API_KEY")
    r.add_argument("--keep-going", action="store_true", help="save results even if many requests failed")
    r.add_argument("--name", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--workers", type=int, default=1)
    r.add_argument("--max-tokens", type=int, default=64)
    r.add_argument("--extra-body", default='{"chat_template_kwargs": {"enable_thinking": false}}',
                   help='JSON sent as extra_body. Defaults to disabling thinking so reasoning cannot eat the '
                        'token budget; pass \'{}\' to keep the server default or {"chat_template_kwargs": '
                        '{"enable_thinking": true}} for a thinking-on ablation.')
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    a = ap.parse_args(argv)

    if a.cmd == "compare":
        print(json.dumps(compare(json.load(open(a.a)), json.load(open(a.b))), indent=2))
        return
    from openai import OpenAI
    client = OpenAI(base_url=a.base_url, api_key=a.api_key or os.getenv("EVAL_API_KEY") or "EMPTY")
    rows = load_rows(a.data_dir, a.split, a.limit)
    served = None
    try:
        served = [m.id for m in client.models.list().data]
        print("server reports models:", served[:10])
    except Exception as e:
        print(f"could not list models ({type(e).__name__}: {str(e)[:160]})")
    extra = json.loads(a.extra_body)
    print("extra_body:", extra or "{} (server default)")
    first = ask(client, a.model, rows[0], extra, a.max_tokens)       # preflight: one request, fail loudly
    if first["error"]:
        sys.exit(f"\nFIRST REQUEST FAILED\n  {first['error'][:400]}\n  -> {hint(first['error'], served)}")
    if first["pred"] is None:
        sys.exit(
            f"\nPREFLIGHT FAILED: the server answered but no pallet count could be parsed.\n"
            f"  reply: {first['raw'][:200]!r}\n"
            f"  -> If the reply is empty, a thinking model is spending the whole max_tokens budget on "
            f"reasoning. Disable thinking with "
            f"--extra-body '{{\"chat_template_kwargs\": {{\"enable_thinking\": false}}}}' or raise "
            f"--max-tokens. If the reply is prose, check that the model follows the JSON instruction.")
    print(f"preflight ok. reply: {first['raw'][:120]!r} -> parsed {first['pred']}")
    print(f"evaluating {a.name} on {len(rows)} {a.split} crops")
    results = run_eval(client, a.model, rows, extra, a.workers, a.max_tokens)
    errs = Counter(r["error"] for r in results if r["error"])
    if errs:
        print("\nREQUEST ERRORS:")
        for msg, c in errs.most_common(3):
            print(f"  {c} x {msg[:300]}")
        if sum(errs.values()) > 0.1 * len(results) and not a.keep_going:
            sys.exit("More than 10% of requests failed, so nothing was saved. " + hint(errs.most_common(1)[0][0], served))
    summary = score(results)
    summary["request_errors"] = sum(errs.values())
    summary["exact_match_ci95"] = bootstrap_ci([1 if r["pred"] == r["gt"] else 0 for r in results])
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    json.dump({"name": a.name, "model": a.model, "split": a.split, "extra_body": json.loads(a.extra_body),
               "summary": summary, "results": results}, open(a.out, "w"), indent=1)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
