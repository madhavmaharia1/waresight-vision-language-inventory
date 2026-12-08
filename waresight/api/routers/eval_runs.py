"""Offline evaluation runs and dataset inspection."""
from __future__ import annotations

import hashlib
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from ..auth import Principal, require_role
from ..problems import Problem

router = APIRouter(tags=["evaluation"])

_ROOT = Path(__file__).resolve().parents[3]


def _results_dir() -> Path:
    return Path(os.environ.get("WARESIGHT_RESULTS_DIR", _ROOT / "results")).resolve()


def _dataset_dirs() -> list[Path]:
    raw = os.environ.get("WARESIGHT_DATASETS_DIR")
    candidates = [Path(p) for p in raw.split(os.pathsep) if p] if raw else [
        _ROOT / "data_out", _ROOT / "data_prep" / "data_out"]
    out = []
    for path in candidates:
        if path.is_dir() and (path / "images").is_dir():
            out.append(path.resolve())
    return out


def _created_at(path: Path) -> str:
    ts = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ")


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _is_eval_run(data: dict) -> bool:
    summary = data.get("summary")
    return isinstance(summary, dict) and "n" in summary and "exact_match" in summary


def _summary(name: str, path: Path, data: dict) -> dict:
    summary = data.get("summary") or {}
    return {
        "name": name,
        "model": data.get("model") or summary.get("model") or "unknown",
        "split": data.get("split") or summary.get("split") or "val",
        "n": int(summary.get("n") or 0),
        "exact_match": float(summary.get("exact_match") or 0.0),
        "mae": float(summary.get("mae") or 0.0),
        "created_at": data.get("created_at") or _created_at(path),
        "synthetic_fixture": bool(data.get("synthetic_fixture", False)),
    }


def _run_files() -> dict[str, Path]:
    out: dict[str, Path] = {}
    folder = _results_dir()
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.json")):
        data = _load(path)
        if _is_eval_run(data):
            out[path.stem] = path
    return out


@router.get("/eval/runs")
async def list_eval_runs(principal: Principal = Depends(require_role("viewer"))):
    return [_summary(name, path, _load(path)) for name, path in _run_files().items()]


@router.get("/eval/runs/{name}")
async def get_eval_run(name: str, principal: Principal = Depends(require_role("viewer"))):
    path = _run_files().get(name)
    if not path:
        raise Problem(404, f"No evaluation run {name}.", code="eval_run_not_found")
    data = _load(path)
    summary = data.get("summary") or {}
    normalized = {
        "n": int(summary.get("n") or 0),
        "parse_failures": int(summary.get("parse_failures") or 0),
        "exact_match": float(summary.get("exact_match") or 0.0),
        "within_1": float(summary.get("within_1") or 0.0),
        "mae": float(summary.get("mae") or 0.0),
        "mean_signed_error": summary.get("mean_signed_error"),
        "presence_precision": float(summary.get("presence_precision") or 0.0),
        "presence_recall": float(summary.get("presence_recall") or 0.0),
        "presence_f1": float(summary.get("presence_f1") or 0.0),
        "median_latency_s": float(summary.get("median_latency_s") or 0.0),
        "baselines": summary.get("baselines") or {
            "always_0_exact": 0.0, "majority_class": 0, "majority_exact": 0.0,
            "guess_from_prior_exact": 0.0,
        },
        "by_kind": summary.get("by_kind") or {},
        "confusion_gt_pred": summary.get("confusion_gt_pred") or {},
    }
    if summary.get("exact_match_ci95") is not None:
        normalized["exact_match_ci95"] = summary["exact_match_ci95"]
    return {
        "name": name, "model": data.get("model") or "unknown",
        "split": data.get("split") or "val",
        "extra_body": data.get("extra_body") or {},
        "summary": normalized,
    }


@router.get("/eval/runs/{name}/failures")
async def list_eval_failures(name: str, limit: int = 50, kind: str | None = None,
                            principal: Principal = Depends(require_role("viewer"))):
    path = _run_files().get(name)
    if not path:
        raise Problem(404, f"No evaluation run {name}.", code="eval_run_not_found")
    data = _load(path)
    failures = data.get("failures") or []
    if kind:
        failures = [f for f in failures if f.get("kind") == kind]
    return failures[:min(max(limit, 1), 200)]


@router.get("/eval/compare")
async def compare_eval_runs(a: str = Query(...), b: str = Query(...),
                            principal: Principal = Depends(require_role("viewer"))):
    runs = _run_files()
    if a not in runs or b not in runs:
        raise Problem(404, "One or both runs do not exist.", code="eval_run_not_found")
    data_a, data_b = _load(runs[a]), _load(runs[b])
    items_a = _paired_items(data_a)
    items_b = _paired_items(data_b)
    if not items_a or not items_b:
        raise Problem(422, "These runs do not contain paired per-item predictions.",
                      code="not_paired")
    shared = sorted(set(items_a) & set(items_b))
    if not shared:
        raise Problem(422, "The runs do not share item ids.", code="not_paired")

    only_b = only_a = exact_a = exact_b = 0
    errors_a: list[float] = []
    errors_b: list[float] = []
    for key in shared:
        ga, pa = items_a[key]
        gb, pb = items_b[key]
        if ga is not None and pa is not None:
            exact_a += int(pa == ga)
            errors_a.append(abs(pa - ga))
        if gb is not None and pb is not None:
            exact_b += int(pb == gb)
            errors_b.append(abs(pb - gb))
        if ga is not None and gb is not None and pa is not None and pb is not None:
            only_b += int(pb == gb and pa != ga)
            only_a += int(pa == ga and pb != gb)

    n = len(shared)
    mae_a = sum(errors_a) / len(errors_a) if errors_a else 0.0
    mae_b = sum(errors_b) / len(errors_b) if errors_b else 0.0
    diff = [e_b - e_a for e_a, e_b in zip(errors_a, errors_b)]
    ci = _mean_ci(diff)
    return {
        "n_paired": n,
        "A": a, "B": b,
        "exact_A": round(exact_a / n, 4) if n else 0.0,
        "exact_B": round(exact_b / n, 4) if n else 0.0,
        "only_B_right": only_b, "only_A_right": only_a,
        "mcnemar_exact_p": round(_mcnemar(only_b, only_a), 6),
        "mae_improvement_B_over_A": round(mae_a - mae_b, 4),
        "mae_improvement_ci95": [round(ci[0], 4), round(ci[1], 4)],
    }


def _paired_items(data: dict) -> dict[str, tuple[Any, Any]]:
    out: dict[str, tuple[Any, Any]] = {}
    for row in data.get("items") or data.get("rows") or []:
        if not isinstance(row, dict):
            continue
        key = str(row.get("id") or row.get("name") or "")
        if not key:
            continue
        gt = row.get("gt", row.get("ground_truth", row.get("expected")))
        pred = row.get("pred", row.get("prediction", row.get("pallet_count")))
        try:
            out[key] = (int(gt) if gt is not None else None, int(pred) if pred is not None else None)
        except (TypeError, ValueError):
            continue
    return out


def _mcnemar(b: int, c: int) -> float:
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2 * tail)


def _mean_ci(values: list[float]) -> tuple[float, float]:
    if len(values) < 2:
        return (0.0, 0.0)
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    margin = 1.96 * math.sqrt(variance / len(values))
    return (mean - margin, mean + margin)


@router.get("/datasets")
async def list_datasets(principal: Principal = Depends(require_role("viewer"))):
    out = []
    for path in _dataset_dirs():
        images = path / "images"
        splits = []
        counts = {"positive": 0, "confuser": 0, "background": 0}
        labels = _load(path / "labels.json") if (path / "labels.json").is_file() else {}
        for split_dir in sorted(p for p in images.iterdir() if p.is_dir()):
            crops = sum(1 for f in split_dir.rglob("*") if f.suffix.lower() in {".jpg", ".jpeg", ".png"})
            split_counts = {"positive": 0, "confuser": 0, "background": 0}
            for entry in labels.get(split_dir.name, []) if isinstance(labels.get(split_dir.name), list) else []:
                kind = entry.get("kind")
                if kind in split_counts:
                    split_counts[kind] += 1
            for k, v in split_counts.items():
                counts[k] += v
            splits.append({"split": split_dir.name, "crops": crops, **split_counts})
        card = ""
        for name in ("CARD.md", "README.md", "card.md"):
            if (path / name).is_file():
                card = (path / name).read_text(errors="replace")
                break
        recipe = ""
        for name in ("recipe.sha256", "SHA256", "manifest.sha256"):
            if (path / name).is_file():
                recipe = (path / name).read_text().strip()
                break
        if not recipe:
            recipe = hashlib.sha256(str(path).encode()).hexdigest()
        out.append({
            "name": path.name,
            "built_at": _created_at(path),
            "recipe_sha256": recipe,
            "card_markdown": card,
            "splits": splits,
            "qa_sheet_urls": [],
        })
    return out


@router.get("/datasets/{name}/images/{path:path}")
async def dataset_image(name: str, path: str):
    for folder in _dataset_dirs():
        if folder.name != name:
            continue
        target = (folder / "images" / path).resolve()
        try:
            target.relative_to((folder / "images").resolve())
        except ValueError:
            raise Problem(404, "Image not found.", code="image_not_found")
        if not target.is_file():
            raise Problem(404, "Image not found.", code="image_not_found")
        return FileResponse(target)
    raise Problem(404, f"No dataset {name}.", code="dataset_not_found")
