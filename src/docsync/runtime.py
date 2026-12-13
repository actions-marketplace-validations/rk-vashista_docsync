"""Glue: build an LLM and an embedder from config + overrides."""

from __future__ import annotations

from pathlib import Path

from .config import Config
from .embeddings import Embedder, make_embedder
from .llm import LLM, make_llm


def build_llm(cfg: Config, *, provider: str | None = None, model: str | None = None,
              base_url: str | None = None, api_key: str = "", no_llm: bool = False,
              env: dict | None = None) -> LLM | None:
    if no_llm:
        return None
    s = cfg.llm
    return make_llm(provider or s.provider, model or s.model, base_url=base_url or s.base_url,
                    api_key=api_key, api_key_env=s.api_key_env, temperature=s.temperature,
                    max_tokens=s.max_tokens, timeout=s.timeout, env=env)


def build_embedder(cfg: Config, root: str | Path, env: dict | None = None) -> Embedder | None:
    e = cfg.embeddings
    return make_embedder(e.provider, e.model, e.base_url, e.api_key_env,
                         cache_dir=Path(root) / ".docsync" / "cache", env=env)
