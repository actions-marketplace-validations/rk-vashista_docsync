"""Pipeline stage 4: generate targeted corrections, gate them, and decide auto-fix vs draft."""

from __future__ import annotations

import difflib
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .detect import Finding, as_bool, as_float, squash
from .doc_parser import DOTTED_RE, INLINE_CODE_RE, STOP
from .llm import LLM, LLMError, complete_json
from .prompts import REPAIR_SYSTEM, VALIDATE_SYSTEM, repair_prompt, validate_prompt


@dataclass
class FixResult:
    finding: Finding
    mode: str  # auto | draft | flag
    old_text: str
    new_text: str = ""
    confidence: float = 0.0
    summary: str = ""
    issues: list[str] = field(default_factory=list)
    attempts: int = 0

    @property
    def diff(self) -> str:
        if not self.new_text:
            return ""
        return "\n".join(difflib.unified_diff(
            self.old_text.splitlines(), self.new_text.splitlines(),
            f"a/{self.finding.section.path}", f"b/{self.finding.section.path}", lineterm="", n=2,
        ))

    def to_dict(self) -> dict:
        return {"section": self.finding.section.brief(), "mode": self.mode,
                "confidence": round(self.confidence, 3), "summary": self.summary,
                "issues": self.issues, "diff": self.diff}


# ------------------------------------------------------------------ deterministic checks


def _span_identifiers(text: str) -> set[str]:
    out: set[str] = set()
    for _, span in INLINE_CODE_RE.findall(text):
        span = span.strip()
        # a lone identifier or call that looks like code (not a plain prose word in backticks)
        if re.fullmatch(r"[A-Za-z_][\w.]*(\(.*\))?", span) and re.search(r"[_.(]|[a-z][A-Z]|^[A-Z]", span):
            m = DOTTED_RE.match(span)
            if m:
                out.add(m.group(0))
    return out


def check_candidate(old: str, new: str, heading_expected: bool, known: set[str],
                    max_changed_ratio: float) -> list[str]:
    """Cheap, deterministic guards that catch the failure modes LLM reviewers tend to miss."""
    problems: list[str] = []
    if not new.strip():
        return ["rewrite is empty"]
    old_lines, new_lines = old.splitlines(), new.splitlines()
    if heading_expected and old_lines[0].strip() != new_lines[0].strip():
        problems.append("the heading line was modified")
    if sum(1 for l in new_lines if l.lstrip().startswith(("```", "~~~"))) % 2:
        problems.append("unbalanced code fences")
    sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    changed = sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal")
    if old_lines and changed / len(old_lines) > max_changed_ratio and changed > 4:
        problems.append(f"rewrite touches {changed} of {len(old_lines)} lines; "
                        "only the stale parts should change")
    old_ids = _span_identifiers(old)
    for ident in sorted(_span_identifiers(new) - old_ids):
        segs = ident.split(".")
        if ident.lower() in STOP or any(s in known or s.lower() in STOP for s in segs):
            continue
        problems.append(f"identifier `{ident}` does not exist in the code")
    return problems


# ------------------------------------------------------------------ generation


_WRAPPER_TAGS = ("section", "original", "proposed")


def _clean_section(text: str) -> str:
    """Undo common wrapping: a markdown code fence, or the prompt's own <section> delimiters
    echoed back by weaker models."""
    text = text.strip("\n")
    for _ in range(3):  # fences and tags can be nested in either order
        m = re.match(r"^```(?:markdown|md)?\n(.*)\n```$", text, re.S)
        if m:
            text = m.group(1).strip("\n")
            continue
        for tag in _WRAPPER_TAGS:
            m = re.match(rf"^\s*<{tag}>\s*\n?(.*?)\n?\s*</{tag}>\s*$", text, re.S)
            if m:
                text = m.group(1).strip("\n")
                break
        else:
            break
    return text


def add_todo_markers(text: str, finding: Finding, todos: list[str], heading_expected: bool) -> str:
    notes = [squash(n) for n in (todos or [finding.reason or "review this section against the code change"])]
    markers = [f"<!-- TODO(docsync): {n} -->" for n in notes if n]
    lines = text.splitlines()
    at = 1 if heading_expected else 0
    return "\n".join(lines[:at] + markers + lines[at:])


def repair_one(llm: LLM, cfg: Config, finding: Finding, known: set[str]) -> FixResult:
    section = finding.section
    heading_expected = section.heading_path != ["(intro)"]
    old = section.content
    r = cfg.repair
    feedback: list[str] = []
    result = FixResult(finding, "flag", old)
    best: tuple[str, float, str, list[str], list[str]] | None = None  # text, conf, summary, todos, issues

    for attempt in range(1, r.max_attempts + 1):
        result.attempts = attempt
        try:
            gen = complete_json(llm, REPAIR_SYSTEM, repair_prompt(
                section, finding.changes, finding.reason, finding.excerpts,
                cfg.detect.max_context_chars, feedback))
        except LLMError as exc:
            result.issues = [f"generation failed: {exc}"]
            break
        new = _clean_section(str(gen.get("updated_section", "")))
        gen_conf = as_float(gen.get("confidence"), 0.5)
        todos = [squash(t) for t in (gen.get("todos") or []) if str(t).strip()] if isinstance(gen.get("todos"), list) else []
        summary = squash(gen.get("summary", ""))

        problems = check_candidate(old, new, heading_expected, known, r.max_changed_ratio)
        val_conf = 0.0
        if not problems:
            try:
                val = complete_json(llm, VALIDATE_SYSTEM, validate_prompt(
                    section, new, finding.changes, cfg.detect.max_context_chars))
                val_conf = as_float(val.get("confidence"), 0.5)
                for key, msg in (("accurate", "does not accurately describe the new code"),
                                 ("preserved_correct_parts", "altered parts that were already correct"),
                                 ("style_consistent", "style is inconsistent with the original")):
                    if not as_bool(val.get(key, True)):
                        problems.append(msg)
                if isinstance(val.get("issues"), list):
                    problems += [squash(i) for i in val["issues"] if str(i).strip()]
            except LLMError as exc:
                problems.append(f"validation failed: {exc}")

        conf = min(gen_conf, val_conf or gen_conf, finding.confidence or 1.0)
        if new and (best is None or len(problems) < len(best[4])):
            best = (new, conf, summary, todos, problems)
        if not problems:
            break
        feedback = problems  # retry once with the reviewer's objections

    if best is None:
        return result
    new, conf, summary, todos, problems = best
    result.new_text, result.confidence, result.summary, result.issues = new, conf, summary, problems
    if (not problems and not todos and finding.change_type == "simple"
            and conf >= r.confidence_threshold):
        result.mode = "auto"
    else:
        result.mode = "draft"
        result.new_text = add_todo_markers(new, finding, todos or [f"Needs human review: {i}" for i in problems[:3]],
                                           heading_expected)
    return result


def repair_findings(llm: LLM, cfg: Config, stale: list[Finding], known: set[str],
                    root: Path | None = None) -> list[FixResult]:
    with ThreadPoolExecutor(max_workers=max(1, cfg.detect.concurrency)) as pool:
        return list(pool.map(lambda f: repair_one(llm, cfg, f, known), stale))


# ------------------------------------------------------------------ applying edits


def apply_fixes(root: str | Path, fixes: list[FixResult], modes: tuple[str, ...] = ("auto",)) -> list[str]:
    """Write fixes into the working tree. Returns the changed file paths."""
    root = Path(root)
    by_file: dict[str, list[FixResult]] = {}
    for f in fixes:
        if f.mode in modes and f.new_text:
            by_file.setdefault(f.finding.section.path, []).append(f)
    changed = []
    for rel, items in by_file.items():
        path = root / rel
        text = path.read_text(encoding="utf-8")
        trailing_newline = text.endswith("\n")
        lines = text.split("\n")
        if trailing_newline:
            lines = lines[:-1]
        # bottom-up so earlier line numbers stay valid
        for fx in sorted(items, key=lambda x: -x.finding.section.start_line):
            s = fx.finding.section
            current = "\n".join(lines[s.start_line - 1 : s.end_line])
            if current != s.content:
                fx.issues.append("file changed since it was analysed; fix not applied")
                fx.mode = "flag"
                continue
            lines[s.start_line - 1 : s.end_line] = fx.new_text.split("\n")
        path.write_text("\n".join(lines) + ("\n" if trailing_newline else ""), encoding="utf-8")
        changed.append(rel)
    return changed
