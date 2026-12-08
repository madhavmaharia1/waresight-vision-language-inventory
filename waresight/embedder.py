"""Text embeddings via EmbeddingGemma 2, with an offline fallback.

EmbeddingGemma 2 is a Google multimodal embedding model (740M parameters, 270M for the text backbone
alone). We use the **text encoder only**: the image encoder is loaded on demand and is not needed for the
knowledge base, which is what keeps this on the CPU next to a 12B model that owns the GPU.

Two things from the model card matter operationally:

* Precision. The model must run in **bf16 or fp32**. In fp16 its activation range overflows and it
  returns NaN *silently* rather than raising, so `torch.float32` is used on CPU.
* Task prefixes. Retrieval is an *asymmetric* task: queries are prefixed with a task instruction and
  documents with a title. Omitting the prefix still works but measurably degrades quality.

`sentence-transformers` and `torch` are optional dependencies: if they are missing (or the weights cannot
be downloaded) `HashingEmbedder` is used instead. It is deterministic and good enough for unit tests and
for demonstrating the pipeline offline, but it is **not** a semantic model and must never be presented as
the evaluated system.
"""
from __future__ import annotations

import hashlib
import math
import os
import re

__all__ = ["EmbeddingGemma", "HashingEmbedder", "get_embedder", "QUERY_PREFIX", "DOC_PREFIX"]

DEFAULT_MODEL = os.environ.get("WARESIGHT_EMBED_MODEL", "google/embeddinggemma-2")
QUERY_PREFIX = "task: question answering | query: "
DOC_PREFIX = "title: {title} | text: {text}"


def _normalise(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0:
        return vector
    return [v / norm for v in vector]


class HashingEmbedder:
    """Deterministic bag-of-words fallback. No semantics, no download, no dependencies."""

    name = "hashing-fallback"
    dim = 384
    semantic = False

    def __init__(self, dim: int = 384):
        self.dim = dim

    def encode(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        out = []
        for text in texts:
            vector = [0.0] * self.dim
            for token in re.findall(r"[a-z0-9\-]+", text.lower()):
                h = int(hashlib.sha1(token.encode()).hexdigest()[:8], 16)
                vector[h % self.dim] += 1.0
            out.append(_normalise(vector))
        return out


class EmbeddingGemma:
    """EmbeddingGemma 2 text encoder running on the CPU in float32."""

    name = DEFAULT_MODEL
    semantic = True

    def __init__(self, model_name: str = DEFAULT_MODEL, dim: int | None = 768):
        import torch  # imported lazily so the rest of the app works without torch
        from sentence_transformers import SentenceTransformer

        self._torch = torch
        self.dim = dim
        self._model = SentenceTransformer(
            model_name,
            model_kwargs={"torch_dtype": torch.float32},
            device="cpu",
        )
        native = self._truncate_dim()
        self.dim = native or dim

    def _truncate_dim(self) -> int | None:
        try:
            return int(self._model.get_embedding_dimension())
        except Exception:
            return None

    def encode(self, texts: list[str], *, query: bool = False) -> list[list[float]]:
        if not texts:
            return []
        prefixed = [QUERY_PREFIX + t if query else t for t in texts]
        encode_kwargs = {"normalize_embeddings": True, "show_progress_bar": False}
        if self.dim:
            # Matryoshka truncation stays lossless down to 256; pass it so vectors match the index.
            encode_kwargs["truncate_dim"] = self.dim
        vectors = self._model.encode(prefixed, **encode_kwargs)
        return [list(map(float, v)) for v in vectors]


def get_embedder(force_fallback: bool = False):
    """Return the best embedder available, falling back to hashing when the model cannot be loaded."""
    if force_fallback or os.environ.get("WARESIGHT_EMBED_FALLBACK") == "1":
        return HashingEmbedder()
    try:
        return EmbeddingGemma()
    except Exception as exc:  # torch missing, no network, weights unavailable
        if os.environ.get("WARESIGHT_EMBED_STRICT") == "1":
            raise
        print(f"[embeddings] falling back to hashing embedder ({type(exc).__name__}: {exc})")
        return HashingEmbedder()
