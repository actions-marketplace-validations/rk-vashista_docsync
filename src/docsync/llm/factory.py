"""Provider registry: names, defaults and environment auto-detection."""

from __future__ import annotations

import os
from dataclasses import dataclass

import httpx

from .anthropic import AnthropicLLM
from .base import LLM, LLMError
from .openai_compat import OpenAICompatLLM


@dataclass(frozen=True)
class Preset:
    kind: str  # "anthropic" | "openai-compat"
    base_url: str
    key_env: str
    default_model: str
    needs_key: bool = True
    embeddings: bool = False  # exposes an OpenAI-style /embeddings endpoint
    default_embedding_model: str = ""


PRESETS: dict[str, Preset] = {
    "anthropic": Preset("anthropic", "https://api.anthropic.com", "ANTHROPIC_API_KEY", "claude-sonnet-5-5"),
    "openai": Preset("openai-compat", "https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4o",
                     embeddings=True, default_embedding_model="text-embedding-3-small"),
    "openrouter": Preset("openai-compat", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
                         "openai/gpt-4o", embeddings=True,
                         default_embedding_model="openai/text-embedding-3-small"),
    "ollama": Preset("openai-compat", "http://localhost:11434/v1", "OLLAMA_API_KEY", "",
                     needs_key=False, embeddings=True, default_embedding_model="nomic-embed-text"),
    "groq": Preset("openai-compat", "https://api.groq.com/openai/v1", "GROQ_API_KEY", ""),
    "together": Preset("openai-compat", "https://api.together.xyz/v1", "TOGETHER_API_KEY", ""),
    "mistral": Preset("openai-compat", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", ""),
    "deepseek": Preset("openai-compat", "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY", ""),
    "gemini": Preset("openai-compat", "https://generativelanguage.googleapis.com/v1beta/openai",
                     "GEMINI_API_KEY", ""),
    # Any OpenAI-compatible endpoint (vLLM, LM Studio, LiteLLM, Azure gateways, ...).
    "custom": Preset("openai-compat", "", "DOCSYNC_API_KEY", "", needs_key=False, embeddings=True),
}
ALIASES = {"claude": "anthropic", "gpt": "openai", "chatgpt": "openai", "openai-compatible": "custom",
           "google": "gemini", "local": "ollama"}
# Order used when provider = "auto".
AUTO_ORDER = ["anthropic", "openai", "openrouter"]


def resolve_provider(name: str) -> str:
    name = (name or "auto").strip().lower()
    return ALIASES.get(name, name)


def detect_provider(env: dict | None = None) -> str | None:
    env = env if env is not None else os.environ
    if env.get("DOCSYNC_API_KEY") and env.get("DOCSYNC_BASE_URL"):
        return "custom"
    for name in AUTO_ORDER:
        if env.get(PRESETS[name].key_env):
            return name
    return None


def get_api_key(provider: str, key_env: str = "", env: dict | None = None) -> str:
    env = env if env is not None else os.environ
    preset = PRESETS[provider]
    for var in filter(None, [key_env, "DOCSYNC_API_KEY", preset.key_env]):
        # DOCSYNC_API_KEY is the universal key; provider-specific var is the fallback.
        if env.get(var):
            return env[var]
    return ""


def make_llm(
    provider: str = "auto",
    model: str = "",
    *,
    base_url: str = "",
    api_key: str = "",
    api_key_env: str = "",
    temperature: float = 0.0,
    max_tokens: int = 4096,
    timeout: float = 120.0,
    env: dict | None = None,
    http: httpx.Client | None = None,
) -> LLM | None:
    """Build an LLM client, or return None when provider is "none" / nothing is configured."""
    provider = resolve_provider(provider)
    if provider in ("none", "off", "disabled"):
        return None
    if provider == "auto":
        detected = detect_provider(env)
        if not detected:
            return None
        provider = detected
    if provider not in PRESETS:
        raise LLMError(f"unknown provider {provider!r}; choose from: {', '.join(sorted(PRESETS))}")
    preset = PRESETS[provider]
    key = api_key or get_api_key(provider, api_key_env, env)
    url = base_url or (env or os.environ).get("DOCSYNC_BASE_URL") or preset.base_url
    model = model or preset.default_model
    if not model:
        raise LLMError(f"provider {provider!r} needs a model: pass --model or set llm.model / DOCSYNC_MODEL")
    if not url:
        raise LLMError(f"provider {provider!r} needs a base URL: pass --base-url or set DOCSYNC_BASE_URL")
    if preset.needs_key and not key:
        raise LLMError(f"provider {provider!r} needs an API key (set {preset.key_env} or DOCSYNC_API_KEY)")
    common = dict(model=model, api_key=key, base_url=url, temperature=temperature,
                  max_tokens=max_tokens, timeout=timeout, http=http, name=provider)
    if preset.kind == "anthropic":
        return AnthropicLLM(**common)
    headers = None
    if provider == "openrouter":
        headers = {"X-Title": "docsync"}
    return OpenAICompatLLM(**common, extra_headers=headers, require_key=preset.needs_key)
