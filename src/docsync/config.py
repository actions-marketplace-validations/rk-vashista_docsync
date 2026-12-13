"""Configuration: .docsync.toml (or [tool.docsync] in pyproject.toml), env vars, CLI flags."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path

DEFAULT_EXCLUDES = [
    ".git/**", "**/.git/**", "node_modules/**", "**/node_modules/**", ".venv/**", "**/.venv/**",
    "venv/**", "**/venv/**", "dist/**", "build/**", "**/__pycache__/**", ".docsync/**",
    "**/site-packages/**", "**/*.min.js", "**/*.d.ts", "CHANGELOG.md", "**/CHANGELOG.md",
    "LICENSE.md",
]
DEFAULT_TEST_PATTERNS = [
    "tests/**", "test/**", "**/tests/**", "**/test/**", "**/__tests__/**", "**/test_*.py",
    "**/*_test.py", "**/conftest.py", "**/*.test.*", "**/*.spec.*", "**/testdata/**",
]


@dataclass
class LLMSettings:
    provider: str = "auto"  # auto | anthropic | openai | openrouter | ollama | ... | custom | none
    model: str = ""
    base_url: str = ""
    api_key_env: str = ""  # name of the env var holding the key (optional override)
    temperature: float = 0.0
    max_tokens: int = 4096
    timeout: float = 120.0


@dataclass
class EmbeddingSettings:
    provider: str = "lexical"  # lexical (local, free) | openai | openrouter | custom | none
    model: str = ""
    base_url: str = ""
    api_key_env: str = ""
    threshold: float = 0.0  # 0 = provider default
    top_k: int = 3


@dataclass
class DetectSettings:
    min_name_score: float = 0.5
    max_sections: int = 25
    max_changes_per_section: int = 6
    max_context_chars: int = 6000  # per code chunk sent to the LLM
    concurrency: int = 4


@dataclass
class RepairSettings:
    enabled: bool = True
    confidence_threshold: float = 0.85  # >= this and a "simple" change => auto-fix
    max_attempts: int = 2
    max_changed_ratio: float = 0.6  # reject rewrites that change more than this share of lines


@dataclass
class GitHubSettings:
    auto_merge: bool = False
    fail_on_stale: bool = False
    dry_run: bool = False
    labels: list[str] = field(default_factory=lambda: ["documentation"])


@dataclass
class Config:
    root: str = "."
    docs: list[str] = field(default_factory=lambda: ["**/*.md", "**/*.mdx"])
    code: list[str] = field(
        default_factory=lambda: ["**/*.py", "**/*.ts", "**/*.tsx", "**/*.js", "**/*.jsx", "**/*.mjs"]
    )
    exclude: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDES))
    tests: list[str] = field(default_factory=lambda: list(DEFAULT_TEST_PATTERNS))
    llm: LLMSettings = field(default_factory=LLMSettings)
    embeddings: EmbeddingSettings = field(default_factory=EmbeddingSettings)
    detect: DetectSettings = field(default_factory=DetectSettings)
    repair: RepairSettings = field(default_factory=RepairSettings)
    github: GitHubSettings = field(default_factory=GitHubSettings)


# ---------------------------------------------------------------- glob matching

_glob_cache: dict[str, re.Pattern] = {}


def _glob_to_regex(pattern: str) -> re.Pattern:
    if pattern in _glob_cache:
        return _glob_cache[pattern]
    i, out = 0, ""
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif c == "*":
            out += "[^/]*"
            i += 1
        elif c == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(c)
            i += 1
    rx = re.compile("^" + out + "$")
    _glob_cache[pattern] = rx
    return rx


def glob_match(path: str, patterns: list[str]) -> bool:
    path = path.replace("\\", "/")
    if path.startswith("./"):
        path = path[2:]
    return any(_glob_to_regex(p).match(path) for p in patterns)


# ---------------------------------------------------------------- loading


def _merge(obj, data: dict) -> None:
    """Recursively copy `data` onto a dataclass instance, ignoring unknown keys."""
    known = {f.name: f for f in fields(obj)}
    for key, value in data.items():
        key = key.replace("-", "_")
        if key not in known:
            continue
        current = getattr(obj, key)
        if is_dataclass(current) and isinstance(value, dict):
            _merge(current, value)
        else:
            setattr(obj, key, value)


def find_config_file(root: Path) -> Path | None:
    for name in (".docsync.toml", "docsync.toml"):
        if (root / name).is_file():
            return root / name
    if (root / "pyproject.toml").is_file():
        try:
            data = tomllib.loads((root / "pyproject.toml").read_text())
        except tomllib.TOMLDecodeError:
            return None
        if "docsync" in data.get("tool", {}):
            return root / "pyproject.toml"
    return None


def load_config(root: str | Path = ".", path: str | Path | None = None) -> Config:
    root = Path(root).resolve()
    cfg = Config(root=str(root))
    file = Path(path) if path else find_config_file(root)
    if file and file.is_file():
        data = tomllib.loads(file.read_text())
        if file.name == "pyproject.toml":
            data = data.get("tool", {}).get("docsync", {})
        else:
            data = data.get("docsync", data)
        _merge(cfg, data)
    # Environment overrides (also how the GitHub Action passes its inputs through).
    env = os.environ
    for var, setter in (
        ("DOCSYNC_PROVIDER", lambda v: setattr(cfg.llm, "provider", v)),
        ("DOCSYNC_MODEL", lambda v: setattr(cfg.llm, "model", v)),
        ("DOCSYNC_BASE_URL", lambda v: setattr(cfg.llm, "base_url", v)),
    ):
        if env.get(var):
            setter(env[var])
    return cfg
