#!/usr/bin/env python3
"""Evaluate retrieval-augmented answering against the tool-only baseline.

Two conditions, same questions, same model:

  * ``tools``      — the agent exactly as it was before the knowledge base
  * ``retrieval``  — the agent with the knowledge index and the injected context

Scoring is deliberately mechanical so it can be reproduced: each question declares the document ids that
count as a correct retrieval and the substrings any correct answer must contain. A question whose answer
needs no retrieval (e.g. "which slot holds SKU-2302?") only checks the answer.

    python -m tools.eval_retrieval --questions tools/questions.json --out results/retrieval_eval.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

from waresight.agent import ChatAgent
from waresight.config import Settings, make_client
from waresight.db import InventoryDB
from waresight.embedder import get_embedder
from waresight.knowledge import KnowledgeIndex

DEFAULT_QUESTIONS = Path("tools/questions.json")
DEFAULT_INDEX = Path("knowledge/index.json")


def score_answer(answer: str, must_contain: list[str], must_not: list[str]) -> bool:
    text = (answer or "").lower()
    if any(bad.lower() in text for bad in must_not):
        return False
    return all(good.lower() in text for good in must_contain) if must_contain else True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", default=str(DEFAULT_QUESTIONS))
    ap.add_argument("--index", default=str(DEFAULT_INDEX))
    ap.add_argument("--db", default="/tmp/ws_prod2/prod.db")
    ap.add_argument("--out", default="results/retrieval_eval.json")
    ap.add_argument("--conditions", nargs="+", default=["tools", "retrieval"])
    a = ap.parse_args(argv)

    questions = json.loads(Path(a.questions).read_text())
    settings = Settings.from_env()
    db = InventoryDB(a.db)

    index = None
    if "retrieval" in a.conditions:
        index = KnowledgeIndex(get_embedder(), Path(a.index))
        if not index.load():
            raise SystemExit(f"no index at {a.index}; run the app once or build it first")

    client = make_client(settings.agent)
    results = {cond: [] for cond in a.conditions}

    for cond in a.conditions:
        print(f"\n=== condition: {cond}")
        for q in questions:
            agent = ChatAgent(client, settings.agent.model, db,
                              temperature=settings.temperature,
                              extra_body=settings.agent.extra_body,
                              max_tokens=settings.agent.max_tokens,
                              knowledge=index if cond == "retrieval" else None)
            t0 = time.perf_counter()
            try:
                answer = agent.ask(q["q"])
                error = None
            except Exception as exc:  # keep going; a failed call is a failed answer
                answer, error = "", f"{type(exc).__name__}: {exc}"
            elapsed = time.perf_counter() - t0

            retrieved = [h["id"] for h in agent.last_retrieval(q["q"])] if cond == "retrieval" else []
            expected_docs = q.get("expect_docs") or []
            hit = (any(doc in retrieved for doc in expected_docs) if expected_docs else None)
            correct = score_answer(answer, q.get("must_contain", []), q.get("must_not", []))

            results[cond].append({
                "id": q["id"], "group": q["group"], "question": q["q"],
                "answer": answer[:600], "error": error,
                "retrieved": retrieved, "expected_docs": expected_docs,
                "retrieval_hit": hit, "correct": correct,
                "latency_s": round(elapsed, 2),
            })
            mark = "ok " if correct else "MISS"
            print(f"  [{mark}] {q['id']:<6} {q['group']:<12} {q['q'][:58]}")

    summary = {}
    for cond, rows in results.items():
        n = len(rows)
        scored_docs = [r for r in rows if r["retrieval_hit"] is not None]
        summary[cond] = {
            "n": n,
            "correct": sum(r["correct"] for r in rows),
            "accuracy": round(sum(r["correct"] for r in rows) / n, 4) if n else None,
            "retrieval_hit_rate": (round(sum(r["retrieval_hit"] for r in scored_docs) / len(scored_docs), 4)
                                   if scored_docs else None),
            "median_latency_s": round(statistics.median(r["latency_s"] for r in rows), 2),
            "by_group": {
                group: {
                    "n": len(grp := [r for r in rows if r["group"] == group]),
                    "accuracy": round(sum(r["correct"] for r in grp) / len(grp), 4) if grp else None,
                }
                for group in sorted({r["group"] for r in rows})
            },
        }

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"summary": summary, "results": results}, indent=1))
    print("\n" + json.dumps(summary, indent=2))
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
