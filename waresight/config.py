"""Runtime settings, read from environment variables so no endpoint is hard-coded.

Two roles can point at two different servers/models:
  vision : the pallet reader (needs a model with a working vision projector)
  agent  : the chat/tool-calling agent (text only is enough, and preferably fast at decoding)
Anything not set per role falls back to the shared WARESIGHT_BASE_URL / _API_KEY / _MODEL.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ENV_FILE = PROJECT_ROOT / ".env"

# Read once per process; values already present in the real environment always win so a shell
# override still works.
_FILE_ENV: dict[str, str] | None = None
_CONFIG_FILE = Path(__file__).resolve().parent.parent / "config.yaml"
_CONFIG: dict | None = None


def _load_config_file() -> dict:
    """Read config.yaml once. Missing file or missing PyYAML -> empty mapping (defaults apply)."""
    global _CONFIG
    if _CONFIG is not None:
        return _CONFIG
    path = Path(os.environ.get("WARESIGHT_CONFIG", _CONFIG_FILE))
    if not path.is_file():
        _CONFIG = {}
        return _CONFIG
    try:
        import yaml
        _CONFIG = yaml.safe_load(path.read_text()) or {}
    except Exception as exc:  # PyYAML absent or the file is malformed
        print(f"[config] ignoring {path}: {type(exc).__name__}: {exc}")
        _CONFIG = {}
    return _CONFIG


def _dotenv() -> dict[str, str]:
    """Parse ``.env`` (KEY=VALUE lines, ``#`` comments, optional quotes). Missing file -> {}."""
    global _FILE_ENV
    if _FILE_ENV is None:
        values: dict[str, str] = {}
        if _ENV_FILE.is_file():
            for line in _ENV_FILE.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, raw = line.partition("=")
                key = key.strip()
                if key.startswith("export "):
                    key = key[len("export "):].strip()
                raw = raw.strip()
                if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
                    raw = raw[1:-1]
                values[key] = raw
        _FILE_ENV = values
    return _FILE_ENV

# Qwen3-family models are "thinking" models. Reasoning tokens would eat the output budget and slow
# every read, so thinking is switched off by default via the chat template. Override per role with
# WARESIGHT_VISION_EXTRA_BODY / WARESIGHT_AGENT_EXTRA_BODY (JSON). Use "{}" for servers that
# reject unknown fields, or '{"chat_template_kwargs": {"enable_thinking": true}}' for an ablation.
DEFAULT_EXTRA_BODY = {"chat_template_kwargs": {"enable_thinking": False}}


@dataclass(frozen=True)
class Endpoint:
    base_url: str
    api_key: str
    model: str
    extra_body: dict = field(default_factory=dict)
    max_tokens: int = 1200
    # Sampling is per role on purpose: the reader must be deterministic (temperature 0) while the
    # agent benefits from some randomness (temperature ~1.0) to avoid repetitive tool loops.
    temperature: float = 0.0
    top_p: float = 1.0
    top_k: int = 0
    min_p: float = 0.0
    repeat_penalty: float = 1.0
    request_timeout_s: float = 120.0

    def sampling(self) -> dict:
        """The subset of parameters an OpenAI-compatible request accepts."""
        return {"temperature": self.temperature, "top_p": self.top_p}


@dataclass(frozen=True)
class Settings:
    vision: Endpoint
    agent: Endpoint
    db_path: str = "waresight.db"
    max_image_side: int = 1280          # longest edge after downscale, bounds vision tokens
    temperature: float = 0.0
    commit_streak: int = 2              # consecutive agreeing observations before state changes
    min_confidence: float = 0.5         # below this an observation goes to the review queue
    parallel_reads: int = 1             # concurrent slot reads; keep <= the server's parallel slots

    # convenience for single-model setups and older call sites
    @property
    def model(self) -> str:
        return self.vision.model

    @classmethod
    def from_env(cls, env=None) -> "Settings":
        """Environment wins over .env, which wins over config.yaml, which wins over the defaults."""
        e = _EnvChain(os.environ if env is None else env, _dotenv())
        cfg = _load_config_file()
        d = cfg.get("defaults") or {}
        v = cfg.get("vision") or {}
        a = cfg.get("agent") or {}

        def pick(role_cfg: dict, role: str, key: str, default):
            """config.yaml value, then WARESIGHT_<ROLE>_<KEY>, then WARESIGHT_<KEY>, then default."""
            base = role_cfg.get(key)
            if base is None:
                base = d.get(key, default)
            override = e.get(f"WARESIGHT_{role}_{key.upper()}")
            if override is None:
                override = e.get(f"WARESIGHT_{key.upper()}")
            return override if override is not None else base

        def flag(value) -> dict:
            return {"chat_template_kwargs": {"enable_thinking": bool(value)}}

        def ep(role_cfg: dict, role: str, max_tokens: int, temperature: float) -> Endpoint:
            raw_body = e.get(f"WARESIGHT_{role}_EXTRA_BODY") or e.get("WARESIGHT_EXTRA_BODY")
            extra = json.loads(raw_body) if raw_body else flag(
                pick(role_cfg, role, "enable_thinking", False))
            return Endpoint(
                base_url=str(pick(role_cfg, role, "base_url", "http://localhost:8080/v1")),
                api_key=str(pick(role_cfg, role, "api_key", "EMPTY")),
                model=str(pick(role_cfg, role, "model", "local-model")),
                extra_body=extra,
                max_tokens=int(pick(role_cfg, role, "max_tokens", max_tokens)),
                temperature=float(pick(role_cfg, role, "temperature", temperature)),
                top_p=float(pick(role_cfg, role, "top_p", 1.0)),
                top_k=int(pick(role_cfg, role, "top_k", 0)),
                min_p=float(pick(role_cfg, role, "min_p", 0.0)),
                repeat_penalty=float(pick(role_cfg, role, "repeat_penalty", 1.0)),
                request_timeout_s=float(pick(role_cfg, role, "request_timeout_s", 120)),
            )

        vision = ep(v, "VISION", 1200, 0.0)
        agent = ep(a, "AGENT", 1500, 1.0)
        return cls(
            vision=vision,
            agent=agent,
            db_path=e.get("WARESIGHT_DB", "waresight.db"),
            max_image_side=int(pick(v, "VISION", "max_image_side", 1280)),
            # retained for older call sites; the per-role values in `vision`/`agent` are authoritative
            temperature=vision.temperature,
            commit_streak=int(e.get("WARESIGHT_COMMIT_STREAK", 2)),
            min_confidence=float(e.get("WARESIGHT_MIN_CONF", 0.5)),
            parallel_reads=int(pick(v, "VISION", "parallel_reads", 1)),
        )


class _EnvChain:
    """.get(key, default) -> environment, then .env, then default (ignoring empty values)."""

    def __init__(self, primary, fallback: dict[str, str]):
        self._chain = (primary, fallback)

    def get(self, key: str, default=None):
        for source in self._chain:
            value = source.get(key)
            if value is not None and str(value).strip() != "":
                return value
        return default


def env(name: str, default: str | None = None) -> str | None:
    """Read a setting with the same precedence used by :meth:`Settings.from_env`."""
    return _EnvChain(os.environ, _dotenv()).get(name, default)


def env_bool(name: str, default: bool) -> bool:
    raw = env(name)
    if raw is None:
        return default
    return str(raw).strip().lower() not in {"0", "false", "off", "no", ""}


def make_client(endpoint: Endpoint):
    """Return an OpenAI-SDK client for a local OpenAI-compatible server (llama-server, vLLM, Ollama...)."""
    from openai import OpenAI

    return OpenAI(base_url=endpoint.base_url, api_key=endpoint.api_key)
