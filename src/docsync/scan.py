"""Enumerate and parse the code and documentation of a repository."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .code_parser import language_of, parse_code
from .config import Config, glob_match
from .doc_parser import parse_markdown
from .gitutil import Git
from .models import CodeChunk, DocSection


@dataclass
class Corpus:
    chunks: list[CodeChunk] = field(default_factory=list)
    sections: list[DocSection] = field(default_factory=list)
    code_files: int = 0
    doc_files: int = 0


def list_files(root: Path) -> list[str]:
    git = Git(root)
    if git.is_repo():
        try:
            return sorted(git.ls_files())
        except Exception:  # pragma: no cover - fall through to a filesystem walk
            pass
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", ".venv", "__pycache__")]
        for f in filenames:
            out.append(os.path.relpath(os.path.join(dirpath, f), root))
    return sorted(out)


def is_test_path(path: str, cfg: Config) -> bool:
    return glob_match(path, cfg.tests)


def is_code_path(path: str, cfg: Config) -> bool:
    return (
        language_of(path) is not None
        and glob_match(path, cfg.code)
        and not glob_match(path, cfg.exclude)
        and not is_test_path(path, cfg)
    )


def is_doc_path(path: str, cfg: Config) -> bool:
    return path.lower().endswith((".md", ".mdx")) and glob_match(path, cfg.docs) and not glob_match(path, cfg.exclude)


def read_text(root: Path, rel: str) -> str | None:
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def scan(root: str | Path, cfg: Config) -> Corpus:
    root = Path(root)
    corpus = Corpus()
    for rel in list_files(root):
        if is_code_path(rel, cfg):
            text = read_text(root, rel)
            if text is not None:
                corpus.chunks.extend(parse_code(rel, text))
                corpus.code_files += 1
        elif is_doc_path(rel, cfg):
            text = read_text(root, rel)
            if text is not None:
                corpus.sections.extend(parse_markdown(rel, text))
                corpus.doc_files += 1
    return corpus
