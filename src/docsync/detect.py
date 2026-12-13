"""Pipeline stages 2-3: map code changes to suspect doc sections and verify staleness with an LLM."""

from __future__ import annotations

import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .changes import ChangeSet, ChunkChange, compute_changes
from .config import Config
from .doc_parser import parse_markdown
from .embeddings import Embedder
from .gitutil import Git
from .graph import Graph
from .llm import LLM, LLMError, complete_json
from .models import CodeChunk, DocSection, Link
from .prompts import VERIFY_SYSTEM, verify_prompt
from .scan import Corpus, is_doc_path, read_text, scan


def as_bool(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "1")
    return bool(v)


def squash(text) -> str:
    """Make model-written free text safe to embed: one line, and no early end of an HTML comment."""
    return " ".join(str(text).split()).replace("-->", "->")


def as_float(v, default: float = 0.0) -> float:
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return default


@dataclass
class Finding:
    section: DocSection
    changes: list[ChunkChange]
    scores: list[float]
    verdict: str  # stale | accurate | unverified | error
    confidence: float = 0.0
    change_type: str = "simple"
    reason: str = ""
    excerpts: list[str] = field(default_factory=list)
    edited_in_pr: bool = False
    error: str = ""

    @property
    def stale(self) -> bool:
        return self.verdict == "stale"

    def to_dict(self) -> dict:
        return {
            "section": self.section.brief(), "verdict": self.verdict, "confidence": self.confidence,
            "change_type": self.change_type, "reason": self.reason, "excerpts": self.excerpts,
            "changes": [{"kind": c.kind, "label": c.label(), "path": c.probe.path} for c in self.changes],
            "edited_in_pr": self.edited_in_pr, "error": self.error,
        }


@dataclass
class CheckResult:
    base: str
    head: str | None
    changeset: ChangeSet
    findings: list[Finding] = field(default_factory=list)
    fixes: list = field(default_factory=list)  # list[repair.FixResult]
    undocumented: list[CodeChunk] = field(default_factory=list)
    skipped_sections: int = 0
    provider: str = "none"
    model: str = ""
    usage: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    corpus_stats: dict = field(default_factory=dict)

    def fix_for(self, section_id: str):
        return next((f for f in self.fixes if f.finding.section.id == section_id), None)

    def counts(self) -> dict:
        accurate = sum(1 for f in self.findings if f.verdict == "accurate")
        stale = [f for f in self.findings if f.stale]
        auto = [f for f in self.fixes if f.mode == "auto"]
        auto_ids = {f.finding.section.id for f in auto}
        return {
            "checked": len(self.findings), "accurate": accurate, "stale": len(stale),
            "auto_fixable": len(auto), "needs_review": sum(1 for f in stale if f.section.id not in auto_ids),
            "unverified": sum(1 for f in self.findings if f.verdict == "unverified"),
            "errors": sum(1 for f in self.findings if f.verdict == "error"),
        }

    def to_dict(self) -> dict:
        return {
            "base": self.base, "head": self.head or "WORKTREE", "provider": self.provider,
            "model": self.model, "counts": self.counts(), "usage": self.usage,
            "findings": [f.to_dict() for f in self.findings],
            "fixes": [f.to_dict() for f in self.fixes],
            "undocumented": [c.brief() for c in self.undocumented],
            "skipped_sections": self.skipped_sections, "notes": self.notes,
            "code_changes": [{"kind": c.kind, "label": c.label(), "path": c.probe.path}
                             for c in self.changeset.changes],
        }


def _log(msg: str) -> None:
    print(f"docsync: {msg}", file=sys.stderr)


def edited_doc_sections(root: Path, cfg: Config, base: str, head: str | None) -> set[str]:
    """Doc section ids whose text differs between base and head (author already touched them)."""
    git, edited = Git(root), set()
    for fc in git.diff_files(base, head):
        path = fc.new_path
        if not path or not is_doc_path(path, cfg):
            continue
        old_text = git.show(base, fc.old_path) if fc.old_path else None
        old = {s.id: s.content_hash for s in parse_markdown(fc.old_path, old_text)} if old_text and fc.old_path else {}
        new_text = git.show(head, path) if head else read_text(root, path)
        for s in parse_markdown(path, new_text or ""):
            if old.get(s.id.replace(path, fc.old_path or path, 1)) != s.content_hash:
                edited.add(s.id)
    return edited


def find_suspects(graph: Graph, changes: list[ChunkChange], cfg: Config
                  ) -> dict[str, list[tuple[ChunkChange, Link]]]:
    """Query the link graph for every meaningful change: sections that might now be stale."""
    probes = [c.probe for c in changes]
    links = graph.links_for(probes, cfg.detect.min_name_score)
    by_section: dict[str, list[tuple[ChunkChange, Link]]] = defaultdict(list)
    for ch in changes:
        for link in links.get(ch.probe.id, []):
            if ch.kind == "added" and link.via == "embedding":
                continue  # a brand-new symbol can't be contradicted by docs that never mention it
            by_section[link.section_id].append((ch, link))
    return by_section


def verify_section(llm: LLM | None, cfg: Config, section: DocSection,
                   items: list[tuple[ChunkChange, Link]], edited: bool) -> Finding:
    items = sorted(items, key=lambda t: -t[1].score)[: cfg.detect.max_changes_per_section]
    changes = [c for c, _ in items]
    scores = [l.score for _, l in items]
    if llm is None:
        return Finding(section, changes, scores, "unverified", 0.0, reason="no LLM configured",
                       edited_in_pr=edited)
    try:
        data = complete_json(llm, VERIFY_SYSTEM,
                             verify_prompt(section, changes, cfg.detect.max_context_chars, edited))
    except LLMError as exc:
        return Finding(section, changes, scores, "error", error=str(exc), edited_in_pr=edited)
    stale = as_bool(data.get("stale"))
    ctype = "complex" if str(data.get("change_type", "")).lower() == "complex" else "simple"
    excerpts = data.get("stale_excerpts") or []
    return Finding(
        section, changes, scores, "stale" if stale else "accurate",
        confidence=as_float(data.get("confidence"), 0.5), change_type=ctype,
        reason=squash(data.get("reason", "")),
        excerpts=[str(e) for e in excerpts] if isinstance(excerpts, list) else [],
        edited_in_pr=edited,
    )


def run_check(root: str | Path, cfg: Config, base: str, head: str | None, llm: LLM | None,
              embedder: Embedder | None, *, repair: bool = True, verbose: bool = True) -> CheckResult:
    """Full pipeline: diff -> semantic changes -> suspects -> LLM verification -> repairs."""
    from .repair import repair_findings  # local import: repair depends on this module

    root = Path(root)
    say = _log if verbose else (lambda _m: None)
    result = CheckResult(base=base, head=head, changeset=ChangeSet(),
                         provider=getattr(llm, "name", "none"), model=getattr(llm, "model", ""))

    say(f"scanning {root} ...")
    corpus: Corpus = scan(root, cfg)
    result.corpus_stats = {"code_files": corpus.code_files, "code_chunks": len(corpus.chunks),
                           "doc_files": corpus.doc_files, "doc_sections": len(corpus.sections)}
    say(f"{len(corpus.chunks)} code chunks, {len(corpus.sections)} doc sections")

    changeset = compute_changes(root, cfg, base, head)
    result.changeset = changeset
    say(f"{changeset.files_changed} files changed, {len(changeset.changes)} semantic code changes "
        f"({changeset.ignored} non-semantic ignored)")
    if not changeset.changes:
        return result

    emb = embedder
    graph = Graph.build(corpus.chunks, corpus.sections, emb, cfg.embeddings.threshold,
                        cfg.embeddings.top_k, with_links=False)
    by_section = find_suspects(graph, changeset.changes, cfg)

    # Added public APIs that no doc mentions: informational only.
    documented = {c.id for sid, items in by_section.items() for c, l in items if l.via != "embedding"}
    result.undocumented = [
        c.new for c in changeset.changes
        if c.kind == "added" and c.new and c.new.is_public
        and c.new.kind in ("function", "class", "endpoint", "cli-command") and c.id not in documented
    ]

    ranked = sorted(by_section.items(), key=lambda kv: -max(l.score for _, l in kv[1]))
    result.skipped_sections = max(0, len(ranked) - cfg.detect.max_sections)
    ranked = ranked[: cfg.detect.max_sections]
    say(f"{len(ranked)} suspect doc sections" + (f" (+{result.skipped_sections} skipped, over limit)"
                                                 if result.skipped_sections else ""))
    if not ranked:
        return result

    edited = edited_doc_sections(root, cfg, base, head)
    if llm is None:
        result.notes.append("No LLM provider configured: suspects were not verified.")

    def work(item):
        sid, items = item
        return verify_section(llm, cfg, graph.sections[sid], items, sid in edited)

    with ThreadPoolExecutor(max_workers=max(1, cfg.detect.concurrency)) as pool:
        result.findings = list(pool.map(work, ranked))
    stale = [f for f in result.findings if f.stale]
    if llm is None:
        say(f"{len(result.findings)} suspect sections left unverified (no LLM)")
    else:
        say(f"verified: {sum(f.verdict == 'accurate' for f in result.findings)} accurate, "
            f"{len(stale)} stale, {sum(f.verdict == 'error' for f in result.findings)} errored")

    if repair and llm is not None and stale and cfg.repair.enabled:
        known = {t for c in corpus.chunks for t in _identifiers(c)}
        result.fixes = repair_findings(llm, cfg, stale, known, root)
        say(f"repairs: {sum(f.mode == 'auto' for f in result.fixes)} auto, "
            f"{sum(f.mode == 'draft' for f in result.fixes)} draft")
    if llm is not None:
        result.usage = {"calls": llm.usage.calls, "input_tokens": llm.usage.input_tokens,
                        "output_tokens": llm.usage.output_tokens}
    return result


def _identifiers(c: CodeChunk) -> set[str]:
    import re

    return set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", f"{c.source} {c.name} {' '.join(c.params)}"))
