#!/usr/bin/env python3
"""Check that the environment can actually run WareSight, and say exactly what to fix.

Run this with the same interpreter you intend to start the API with:

    .venv/bin/python -m tools.check_env

It answers the three questions that cause almost every "it will not start" report:
  1. Am I using the right Python, with the right packages?
  2. Can I reach the model server, and does it serve the model I configured?
  3. Does the embedding model load, and is the knowledge index present?
"""
from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
OK, WARN, BAD = "  ok  ", " warn ", " FAIL "


def _line(status: str, message: str, detail: str = "") -> None:
    print(f"[{status}] {message}" + (f"  —  {detail}" if detail else ""))


def check_interpreter() -> tuple[bool, bool]:
    """-> (usable, is_the_project_venv). Any virtualenv is usable; the project one is preferred."""
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    expected = (PROJECT / ".venv").absolute()
    # Do NOT resolve: a venv's bin/python is usually a symlink to the base interpreter, and resolving it
    # would make a correct venv look like the system Python.
    here = Path(sys.executable).absolute()
    good = expected in here.parents or str(here).startswith(str(expected))
    if good:
        _line(OK, "interpreter", str(here))
        return True, True
    if in_venv:
        _line(WARN, "interpreter", f"{here} — a virtualenv, but not the project's {expected}")
        print("        Runnable, but the project's dependencies were installed into .venv.")
        print("        Recommended: source .venv/bin/activate")
        return True, True
    _line(BAD, "interpreter is the system Python", str(here))
    print("        Fix: use .venv/bin/python, or run `source .venv/bin/activate`")
    return False, False


def check_packages() -> bool:
    required = ["fastapi", "uvicorn", "httpx", "openai", "pydantic", "PIL", "yaml"]
    optional = ["torch", "sentence_transformers", "multipart"]
    missing = [m for m in required if not _can_import(m)]
    optional_missing = [m for m in optional if not _can_import(m)]
    if missing:
        _line(BAD, "required packages missing", ", ".join(missing))
        print("        Fix: pip install -r requirements.txt "
              "--extra-index-url https://download.pytorch.org/whl/cpu")
        return False
    _line(OK, "required packages present")
    if optional_missing:
        _line(WARN, "optional packages missing", ", ".join(optional_missing))
        if "torch" in optional_missing or "sentence_transformers" in optional_missing:
            print("        The API still runs; knowledge retrieval falls back to the hashing embedder,")
            print("        which has no semantics. Install without the CPU index if you have a GPU:")
            print("        pip install torch torchvision sentence-transformers")
    return True


def _can_import(name: str) -> bool:
    try:
        importlib.import_module(name)
        return True
    except Exception:
        return False


def check_model_server() -> bool:
    try:
        from waresight.config import Settings
        from waresight.cli import check_connection
    except Exception as exc:
        _line(BAD, "cannot import waresight", f"{type(exc).__name__}: {exc}")
        return False
    settings = Settings.from_env()
    print(f"        vision: {settings.vision.base_url}  model={settings.vision.model}")
    print(f"        agent:  {settings.agent.base_url}  model={settings.agent.model}")
    code = check_connection(settings)
    return code == 0


def check_knowledge() -> None:
    try:
        from waresight.config import Settings  # noqa: F401
        from waresight.embedder import HashingEmbedder, get_embedder
        from waresight.knowledge import KnowledgeIndex
    except Exception as exc:
        _line(WARN, "knowledge module unavailable", f"{type(exc).__name__}: {exc}")
        return

    os.environ.setdefault("WARESIGHT_EMBED_STRICT", "1")
    try:
        embedder = get_embedder()
        kind = "semantic" if getattr(embedder, "semantic", False) else "fallback (no semantics)"
        _line(OK if embedder.semantic else WARN, "embedding model loaded",
              f"{getattr(embedder, 'name', '?')} dim={embedder.dim} · {kind}")
    except Exception as exc:
        _line(WARN, "embedding model NOT loaded, will fall back",
              f"{type(exc).__name__}: {str(exc)[:120]}")
        print("        The API still starts. Retrieval quality drops sharply; it is not semantic.")
        return

    index_path = Path("knowledge/index.json")
    if index_path.is_file():
        index = KnowledgeIndex(embedder, index_path)
        if index.load():
            _line(OK, "knowledge index", f"{len(index.documents)} documents at {index_path}")
        else:
            _line(WARN, "knowledge index is stale or unreadable", "it will be rebuilt on first use")
    else:
        _line(WARN, "knowledge index not built yet", "it is built automatically on first use")

    docs = Path("knowledge/documents")
    n = len(list(docs.glob("*.md"))) + len(list(docs.glob("*.txt"))) if docs.is_dir() else 0
    _line(OK if n else WARN, "operator documents", f"{n} file(s) in {docs}")


def main() -> int:
    print(f"Checking {PROJECT}\n")
    usable, _ = check_interpreter()
    results = [usable, check_packages(), check_model_server()]
    print()
    check_knowledge()
    print()
    if all(results):
        print("Ready. Start the API with:")
        print("  source .venv/bin/activate")
        print("  uvicorn waresight.api.main:app --host 127.0.0.1 --port 8020")
        return 0
    print("Not ready — fix the FAIL lines above.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
