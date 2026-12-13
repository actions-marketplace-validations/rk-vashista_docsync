"""Embedders: a free local lexical one (default) and OpenAI-compatible API ones (opt-in)."""

from __future__ import annotations

import json
import math
import os
import re
import zlib
from collections import Counter
from pathlib import Path
from typing import Protocol

import httpx

from .llm.base import LLMError
from .llm.factory import PRESETS, get_api_key, resolve_provider
from .models import sha

try:  # optional speed-up for dense API vectors
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

SparseVec = dict[int, float]
Vec = SparseVec | list[float]

_WORD = re.compile(r"[A-Za-z][a-z]+|[A-Z]+(?![a-z])|\d+")
_STOP = set("""a an the and or of to in on for with is are be by as at it its this that from
 def return self none true false if else elif not import class pass raise yield async await
 str int float bool list dict set tuple optional any""".split())
DIMS = 2 ** 16


def tokens(text: str) -> list[str]:
    """Split identifiers (snake_case, camelCase) and prose into lowercase word tokens."""
    out = []
    for w in _WORD.findall(text.replace("_", " ")):
        w = w.lower()
        if len(w) > 1 and w not in _STOP:
            out.append(w)
    return out


class Embedder(Protocol):
    name: str
    default_threshold: float

    def fit(self, texts: list[str]) -> None: ...
    def embed(self, texts: list[str]) -> list[Vec]: ...


class LexicalEmbedder:
    """TF-IDF over identifier-aware tokens, hashed into a sparse vector. No network, no cost."""

    name = "lexical"
    default_threshold = 0.30

    def __init__(self) -> None:
        self.idf: dict[str, float] = {}
        self.default_idf = 1.0

    def fit(self, texts: list[str]) -> None:
        df: Counter = Counter()
        for t in texts:
            df.update(set(tokens(t)))
        n = max(len(texts), 1)
        self.idf = {w: math.log((1 + n) / (1 + c)) + 1.0 for w, c in df.items()}
        self.default_idf = math.log(1 + n) + 1.0

    def embed(self, texts: list[str]) -> list[Vec]:
        out: list[Vec] = []
        for t in texts:
            tf = Counter(tokens(t))
            vec: SparseVec = {}
            for w, c in tf.items():
                idx = zlib.crc32(w.encode()) % DIMS
                vec[idx] = vec.get(idx, 0.0) + (1 + math.log(c)) * self.idf.get(w, self.default_idf)
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            out.append({k: v / norm for k, v in vec.items()})
        return out


class APIEmbedder:
    """OpenAI-compatible `/embeddings` endpoint (OpenAI, OpenRouter, Ollama, vLLM, ...)."""

    default_threshold = 0.50

    def __init__(self, provider: str, model: str, base_url: str, api_key: str,
                 cache_path: Path | None = None, http: httpx.Client | None = None, batch: int = 64):
        self.name = provider
        self.model, self.base_url, self.api_key = model, base_url.rstrip("/"), api_key
        self.http = http or httpx.Client(timeout=60)
        self.cache_path, self.batch = cache_path, batch
        self.cache: dict[str, list[float]] = {}
        if cache_path and cache_path.is_file():
            try:
                self.cache = json.loads(cache_path.read_text())
            except (OSError, json.JSONDecodeError):
                self.cache = {}

    def fit(self, texts: list[str]) -> None:  # nothing to fit
        pass

    def _key(self, text: str) -> str:
        return sha(f"{self.model}\0{text}")

    def embed(self, texts: list[str]) -> list[Vec]:
        todo = [t for t in dict.fromkeys(texts) if self._key(t) not in self.cache]
        for i in range(0, len(todo), self.batch):
            part = [t[:8000] for t in todo[i : i + self.batch]]
            headers = {"content-type": "application/json"}
            if self.api_key:
                headers["authorization"] = f"Bearer {self.api_key}"
            resp = self.http.post(f"{self.base_url}/embeddings", headers=headers,
                                  json={"model": self.model, "input": part})
            if resp.status_code >= 400:
                raise LLMError(f"embeddings: HTTP {resp.status_code}: {resp.text[:300]}")
            data = sorted(resp.json()["data"], key=lambda d: d.get("index", 0))
            for text, item in zip(todo[i : i + self.batch], data):
                self.cache[self._key(text)] = item["embedding"]
        if todo and self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self.cache))
        return [self.cache[self._key(t)] for t in texts]


def make_embedder(provider: str, model: str = "", base_url: str = "", api_key_env: str = "",
                  cache_dir: Path | None = None, env: dict | None = None,
                  http: httpx.Client | None = None) -> Embedder | None:
    provider = resolve_provider(provider) if provider else "lexical"
    if provider in ("none", "off"):
        return None
    if provider in ("lexical", "local", "auto"):
        return LexicalEmbedder()
    preset = PRESETS.get(provider)
    if not preset or not preset.embeddings:
        raise LLMError(f"embeddings provider {provider!r} is unsupported; use lexical, openai, "
                       "openrouter, ollama or custom")
    model = model or preset.default_embedding_model
    url = base_url or (env or os.environ).get("DOCSYNC_EMBEDDINGS_BASE_URL") or preset.base_url
    if not model or not url:
        raise LLMError(f"embeddings provider {provider!r} needs embeddings.model and embeddings.base_url")
    key = get_api_key(provider, api_key_env, env)
    if preset.needs_key and not key:
        raise LLMError(f"embeddings provider {provider!r} needs an API key ({preset.key_env})")
    cache = (cache_dir / f"embeddings-{provider}-{sha(model)}.json") if cache_dir else None
    return APIEmbedder(provider, model, url, key, cache, http)


# ------------------------------------------------------------------ similarity


def _sparse_dot(a: SparseVec, b: SparseVec) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(k, 0.0) for k, v in a.items())


def top_k_similar(query: Vec, candidates: list[Vec], k: int, threshold: float) -> list[tuple[int, float]]:
    """Indices and cosine similarity of the best candidates above `threshold`."""
    if not candidates:
        return []
    if isinstance(query, dict):
        sims = [_sparse_dot(query, c) for c in candidates]  # type: ignore[arg-type]
    elif np is not None:
        q = np.asarray(query, dtype=float)
        m = np.asarray(candidates, dtype=float)
        denom = (np.linalg.norm(m, axis=1) * (np.linalg.norm(q) or 1.0)) + 1e-12
        sims = list((m @ q) / denom)
    else:  # pure-python fallback
        qn = math.sqrt(sum(x * x for x in query)) or 1.0
        sims = []
        for c in candidates:
            cn = math.sqrt(sum(x * x for x in c)) or 1.0  # type: ignore[union-attr]
            sims.append(sum(x * y for x, y in zip(query, c)) / (qn * cn))  # type: ignore[arg-type]
    ranked = sorted(((i, float(s)) for i, s in enumerate(sims)), key=lambda t: -t[1])
    return [(i, s) for i, s in ranked[:k] if s >= threshold]
