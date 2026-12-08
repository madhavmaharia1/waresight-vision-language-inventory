# Configuration

Model endpoints and sampling live in **`config.yaml`** at the project root. Machine-specific state lives in
`.env`. Nothing needs recompiling, and the API picks the values up on restart.

```
config.yaml   model endpoints, sampling, image size, parallelism   ← edit this
.env          database path, media path, mock/auth switches        ← machine specific
environment   WARESIGHT_* variables                                ← per-run overrides
```

## Precedence

| Priority | Source | Example |
|---|---|---|
| 1 (highest) | environment variable | `WARESIGHT_VISION_TEMPERATURE=0.2 python -m waresight.cli read frame.jpg` |
| 2 | `.env` | machine-local state |
| 3 | `config.yaml` | the committed defaults |
| 4 (lowest) | built-in defaults | `temperature 0.0` for vision, `1.0` for agent |

A role-specific variable (`WARESIGHT_VISION_*`, `WARESIGHT_AGENT_*`) beats a shared one
(`WARESIGHT_*`), so a single run can override one role without disturbing the other.

## `config.yaml`

```yaml
defaults:            # inherited by any key a role does not set
  base_url: http://192.168.1.134:8080/v1
  api_key: EMPTY
  model: gemma4-12b-finetune-new

vision:              # the slot reader
  base_url: http://192.168.1.134:8080/v1
  model: gemma4-12b-finetune-new
  temperature: 0.0   # deterministic: the same crop must give the same reading
  top_p: 1.0
  max_tokens: 1200
  max_image_side: 1280
  enable_thinking: false
  parallel_reads: 8  # keep <= llama-server --parallel (-np)

agent:               # the chat assistant
  base_url: http://192.168.1.134:8080/v1
  model: gemma4-12b-finetune-new
  temperature: 1.0   # non-zero: stops the tool-calling loop becoming repetitive
  top_p: 0.95
  max_tokens: 1500
  enable_thinking: false

embeddings:          # knowledge retrieval
  model: google/embeddinggemma-2
  min_score: 0.62
  top_k: 6
```

### Why temperature is per role

The two roles want opposite behaviour, and this used to be a single shared value:

| Role | Temperature | Reason |
|---|---|---|
| **vision** | **0.0** | it is a measurement. The same crop must produce the same reading, or the commit-streak debounce would never settle |
| **agent** | **1.0** | it is a conversation. At temperature 0 the model tends to repeat the same tool call in a loop |

Verified on the wire: the reader sends `temperature=0.0` and the agent sends `temperature=1.0`.

### Splitting the roles onto two servers

Point one role at a different port and nothing else changes:

```yaml
agent:
  base_url: http://192.168.1.134:8081/v1
  model: qwen3.5-9b
```

This is the configuration to use when a fast text-only model should serve the chat while the fine-tuned
12B stays dedicated to perception.

## Runtime settings that are *not* in `config.yaml`

A few values are editable at runtime from **Settings** in the UI and are stored in the database:
`rollout_mode`, `commit_streak`, `min_confidence`, `stale_after_s`, `frame_retention_days`, `timezone`.
They change how the *tracker* behaves, not how the model is called, so they do not belong in a file that is
read at startup.

## Inspecting the effective configuration

```bash
# from the CLI
python -c "from waresight.config import Settings; s=Settings.from_env(); print(s.vision, s.agent)"

# from the API (admin)
curl http://127.0.0.1:8020/api/v1/system/models/config
```

The API endpoint returns the resolved values — including which `config.yaml` keys were overridden by the
environment — so you can confirm what is actually in effect rather than what you think you set.
