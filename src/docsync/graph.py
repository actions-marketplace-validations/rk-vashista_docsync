"""The code-to-docs link graph: which doc sections describe which code chunks."""

from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import __version__
from .embeddings import Embedder, tokens, top_k_similar
from .models import CodeChunk, DocSection, Link

SKIP_NAMES = {"__init__", "__repr__", "__str__", "main", "setup", "run"}


def chunk_text(c: CodeChunk) -> str:
    return f"{c.qualname}\n{c.signature}\n{c.docstring}\n{c.source[:1200]}"


def section_text(s: DocSection) -> str:
    return f"{' '.join(s.heading_path)}\n{s.content[:3000]}"


def _suffixes(qualname: str) -> list[str]:
    parts = qualname.split("#")[0].split(".")
    return [".".join(parts[i:]) for i in range(len(parts))]


@dataclass
class Graph:
    chunks: dict[str, CodeChunk] = field(default_factory=dict)
    sections: dict[str, DocSection] = field(default_factory=dict)
    links: list[Link] = field(default_factory=list)
    embedder_name: str = "lexical"

    # internal lookup tables (rebuilt by `_index`)
    _ref_index: dict[str, list[str]] = field(default_factory=dict, repr=False)
    _name_count: dict[str, int] = field(default_factory=dict, repr=False)
    _embedder: Embedder | None = field(default=None, repr=False)
    _section_vecs: dict[str, object] = field(default_factory=dict, repr=False)
    _section_words: dict[str, set] = field(default_factory=dict, repr=False)
    _threshold: float = 0.0
    _top_k: int = 3

    # ---------------------------------------------------------------- construction
    def _index(self) -> None:
        idx: dict[str, list[str]] = defaultdict(list)
        for s in self.sections.values():
            for r in s.refs:
                idx[r].append(s.id)
        self._ref_index = dict(idx)
        counts: dict[str, int] = defaultdict(int)
        for c in self.chunks.values():
            counts[c.name] += 1
        self._name_count = dict(counts)
        self._section_words = {
            s.id: set(tokens(" ".join(s.heading_path) + " " + s.content)) for s in self.sections.values()
        }

    @classmethod
    def build(cls, chunks: list[CodeChunk], sections: list[DocSection],
              embedder: Embedder | None = None, threshold: float = 0.0, top_k: int = 3,
              min_name_score: float = 0.5, with_links: bool = True) -> Graph:
        g = cls(chunks={c.id: c for c in chunks}, sections={s.id: s for s in sections})
        g._index()
        g._embedder, g._top_k = embedder, top_k
        if embedder:
            g.embedder_name = embedder.name
            g._threshold = threshold or embedder.default_threshold
            embedder.fit([chunk_text(c) for c in chunks] + [section_text(s) for s in sections])
            vecs = embedder.embed([section_text(s) for s in sections])
            g._section_vecs = {s.id: v for s, v in zip(sections, vecs)}
        if with_links:
            public = [c for c in chunks if c.is_public]
            g.links = [l for ls in g.links_for(public, min_name_score).values() for l in ls]
        return g

    # ---------------------------------------------------------------- linking
    def name_links(self, chunk: CodeChunk, min_score: float = 0.5) -> list[Link]:
        """Sections that mention the chunk by name (exact qualname, or unique simple name)."""
        if chunk.name in SKIP_NAMES:
            return []
        n_same = self._name_count.get(chunk.name, 0) + (0 if chunk.id in self.chunks else 1)
        found: dict[str, Link] = {}

        def hit(section_id: str, score: float, token: str) -> None:
            if score < min_score:
                return
            cur = found.get(section_id)
            if cur is None:
                found[section_id] = Link(chunk.id, section_id, score, "name", [token])
            else:
                cur.score = max(cur.score, score)
                if token not in cur.matched:
                    cur.matched.append(token)

        # qualified mentions: `Client.get_user`, `acme.Client.get_user`
        for suffix in _suffixes(chunk.qualname):
            if "." in suffix:
                for sid in self._ref_index.get(suffix, []):
                    hit(sid, 1.0, suffix)
        # simple-name mentions are weaker the more chunks share the name
        simple = 0.9 if n_same <= 1 else (0.55 if n_same <= 3 else 0.0)
        if len(chunk.name) >= 3 and simple:
            for sid in self._ref_index.get(chunk.name, []):
                hit(sid, simple, chunk.name)
        return list(found.values())

    def word_links(self, chunk: CodeChunk) -> list[Link]:
        """Prose mentions of constants/fields: `DEFAULT_TIMEOUT_CONFIG` <- "the default timeout ...".

        Docs usually describe a config value in words instead of naming it. A section links when it
        contains at least two of the identifier's words (and most of them for longer names).
        """
        if chunk.kind not in ("constant", "field"):
            return []
        words = list(dict.fromkeys(tokens(chunk.name)))
        if len(words) < 2:
            return []
        need = max(2, math.ceil(0.6 * len(words)))
        out = []
        for sid, section_words in self._section_words.items():
            hits = [w for w in words if w in section_words]
            if len(hits) >= need:
                out.append(Link(chunk.id, sid, 0.6, "words", hits))
        return out

    def links_for(self, chunks: list[CodeChunk], min_name_score: float = 0.5) -> dict[str, list[Link]]:
        """Name links plus embedding links for any chunks (in the graph or not, e.g. removed ones)."""
        result = {c.id: self.name_links(c, min_name_score) for c in chunks}
        for c in chunks:
            linked = {l.section_id for l in result[c.id]}
            result[c.id] += [l for l in self.word_links(c) if l.section_id not in linked]
        if self._embedder and self._section_vecs and chunks:
            ids = list(self._section_vecs)
            cand = [self._section_vecs[i] for i in ids]
            vecs = self._embedder.embed([chunk_text(c) for c in chunks])
            for c, v in zip(chunks, vecs):
                have = {l.section_id: l for l in result[c.id]}
                for i, sim in top_k_similar(v, cand, self._top_k, self._threshold):  # type: ignore[arg-type]
                    sid = ids[i]
                    if sid in have:
                        have[sid].via = "name+embedding"
                    else:
                        result[c.id].append(Link(c.id, sid, round(min(sim, 1.0), 3), "embedding"))
        return result

    # ---------------------------------------------------------------- queries / persistence
    def sections_for(self, chunk_id: str) -> list[tuple[DocSection, Link]]:
        out = [(self.sections[l.section_id], l) for l in self.links if l.chunk_id == chunk_id]
        return sorted(out, key=lambda t: -t[1].score)

    def chunks_for(self, section_id: str) -> list[tuple[CodeChunk, Link]]:
        out = [(self.chunks[l.chunk_id], l) for l in self.links if l.section_id == section_id]
        return sorted(out, key=lambda t: -t[1].score)

    def to_json(self) -> dict:
        return {
            "version": 1, "docsync": __version__, "generated_at": int(time.time()),
            "embedder": self.embedder_name,
            "chunks": [
                {**c.brief(), "path": c.path, "qualname": c.qualname, "name": c.name,
                 "signature_hash": c.signature_hash, "semantic_hash": c.semantic_hash,
                 "public": c.is_public}
                for c in self.chunks.values()
            ],
            "sections": [
                {**s.brief(), "path": s.path, "refs": s.refs, "content_hash": s.content_hash}
                for s in self.sections.values()
            ],
            "links": [asdict(l) for l in self.links],
        }

    def save(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_json(), indent=2, sort_keys=False) + "\n")


def load_graph_json(path: str | Path) -> dict:
    return json.loads(Path(path).read_text())
