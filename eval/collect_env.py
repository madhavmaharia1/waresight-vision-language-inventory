"""Print a Markdown environment snapshot to paste into the report's hardware/software section.

  python -m eval.collect_env
Reads the endpoints from the same WARESIGHT_* variables the app uses. Every probe is best-effort:
a missing tool prints 'n/a' instead of failing.
"""
from __future__ import annotations

import json
import platform
import shutil
import subprocess
import sys
import urllib.request
from importlib import metadata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from waresight.config import Settings  # noqa: E402


def sh(cmd: str) -> str:
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=15).stdout.strip() or "n/a"
    except Exception:
        return "n/a"


def get(url: str) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=8) as r:
            return json.load(r)
    except Exception:
        return None


def meminfo_gb() -> str:
    try:
        kb = int([l for l in open("/proc/meminfo") if l.startswith("MemTotal")][0].split()[1])
        return f"{kb / 1024 / 1024:.1f} GB"
    except Exception:
        return "n/a"


def main():
    s = Settings.from_env()
    print("## Hardware and software snapshot\n")
    print("| Item | Value |\n|---|---|")
    print(f"| OS | {platform.platform()} |")
    print(f"| CPU | {sh(chr(34) + 'lscpu' + chr(34) + ' | grep \"Model name\" | sed \"s/Model name:\\\\s*//\"')} |")
    print(f"| CPU cores (logical) | {sh('nproc')} |")
    print(f"| System RAM | {meminfo_gb()} |")
    print(f"| Storage (project dir) | {sh('df -h . | tail -1')} |")
    gpus = sh("nvidia-smi --query-gpu=name,memory.total,driver_version,compute_cap --format=csv,noheader") if shutil.which("nvidia-smi") else "n/a"
    for i, line in enumerate(gpus.splitlines()):
        print(f"| GPU {i} (name, VRAM, driver, compute cap) | {line} |")
    print(f"| CUDA toolkit | {sh('nvcc --version | tail -1') if shutil.which('nvcc') else 'n/a'} |")
    print(f"| Python | {platform.python_version()} |")
    for pkg in ("openai", "pydantic", "pillow"):
        try:
            print(f"| {pkg} | {metadata.version(pkg)} |")
        except Exception:
            print(f"| {pkg} | n/a |")
    print("\n## Model endpoints\n")
    print("| Role | Base URL | Model id (as served) | extra_body | max_tokens |\n|---|---|---|---|---|")
    for role, ep in (("vision", s.vision), ("agent", s.agent)):
        print(f"| {role} | {ep.base_url} | {ep.model} | `{json.dumps(ep.extra_body)}` | {ep.max_tokens} |")
    print("\n### Server-reported details (best effort)\n")
    for role, ep in (("vision", s.vision), ("agent", s.agent)):
        root = ep.base_url.rsplit("/v1", 1)[0]
        models, props = get(ep.base_url + "/models"), get(root + "/props")
        print(f"**{role}**: /v1/models -> `{json.dumps(models)[:300] if models else 'unreachable'}`")
        if props:
            keep = {k: props.get(k) for k in ("model_path", "total_slots", "modalities", "build_info") if k in props}
            print(f"  /props -> `{json.dumps(keep)}`")
        print()
    print("Fill by hand: model file + quantisation, mmproj file, server flags (copy the exact command line), "
          "context size, parallel slots, measured prefill/decode tokens per second, per-image encode time.")


if __name__ == "__main__":
    main()
