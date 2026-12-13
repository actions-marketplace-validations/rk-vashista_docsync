"""Core data model shared by every stage of the pipeline."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


@dataclass
class CodeChunk:
    """A semantic unit of code: function, method, class, field, constant, CLI arg, endpoint."""

    id: str  # "<path>::<qualname>", stable across runs
    path: str
    qualname: str
    name: str
    kind: str  # function | method | class | field | constant | endpoint | cli-arg | cli-command
    language: str
    signature: str
    docstring: str
    source: str
    start_line: int
    end_line: int
    signature_hash: str  # changes when the public surface changes
    semantic_hash: str  # changes when behaviour changes (ignores comments/whitespace/docstrings)
    rename_hash: str = ""  # like semantic_hash but blind to the chunk's own name
    is_public: bool = True
    params: list[str] = field(default_factory=list)

    def brief(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "signature": self.signature,
            "lines": [self.start_line, self.end_line],
        }


@dataclass
class DocSection:
    """A markdown section: heading plus the text up to the next heading."""

    id: str  # "<path>::Heading > Sub heading"
    path: str
    heading_path: list[str]
    level: int
    content: str  # includes the heading line
    start_line: int  # 1-based, inclusive
    end_line: int  # 1-based, inclusive (last non-blank line)
    refs: list[str]
    content_hash: str

    @property
    def title(self) -> str:
        return " > ".join(self.heading_path) if self.heading_path else self.path

    def brief(self) -> dict:
        return {"id": self.id, "title": self.title, "lines": [self.start_line, self.end_line]}


@dataclass
class Link:
    chunk_id: str
    section_id: str
    score: float
    via: str  # "name" | "embedding"
    matched: list[str] = field(default_factory=list)
