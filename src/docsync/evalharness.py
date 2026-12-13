"""Accuracy evaluation: apply known mutations to a fixture repo and score docsync against them."""

from __future__ import annotations

import copy
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .detect import CheckResult, run_check
from .embeddings import Embedder
from .llm import LLM

DATA = Path(__file__).parent / "eval_data"


@dataclass
class CaseResult:
    id: str
    description: str
    expected: list[str]
    flagged: list[str]
    tp: int = 0
    fp: int = 0
    fn: int = 0
    fix_checked: int = 0
    fix_ok: int = 0
    auto: int = 0
    error: str = ""
    details: list[str] = field(default_factory=list)
    failed_fixes: dict = field(default_factory=dict)  # section title -> proposed text (for debugging)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "PATH": __import__("os").environ["PATH"],
                        "HOME": str(cwd)})


def apply_mutation(root: Path, case_id: str, m: dict) -> None:
    path = root / m["path"]
    if "create" in m:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(m["create"])
        return
    text = path.read_text()
    if "append" in m:
        path.write_text(text + m["append"])
        return
    n = text.count(m["find"])
    if n == 0 or (n > 1 and not m.get("all")):
        raise ValueError(f"case {case_id}: pattern found {n}x in {m['path']}: {m['find'][:60]!r}")
    path.write_text(text.replace(m["find"], m["replace"]))


def _strip_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def matches(expected: str, section) -> bool:
    """`README.md::Orders > Listing orders` matches a section in README.md whose heading path
    ends with `Orders > Listing orders` (the document's H1 title is ignored)."""
    path, _, tail = expected.partition("::")
    if section.path != path:
        return False
    title = " > ".join(section.heading_path)
    return title == tail or title.endswith(" > " + tail)


def score_case(case: dict, result: CheckResult, *, verified: bool) -> CaseResult:
    expected = case.get("expected_stale", [])
    if verified:
        flagged = [f for f in result.findings if f.stale]
    else:  # no-LLM mode: every suspect counts as flagged
        flagged = [f for f in result.findings if f.verdict in ("unverified", "stale")]
    cr = CaseResult(case["id"], case.get("description", ""), expected, [f.section.id for f in flagged])
    hit = [e for e in expected if any(matches(e, f.section) for f in flagged)]
    cr.tp, cr.fn = len(hit), len(expected) - len(hit)
    false_alarms = [f for f in flagged if not any(matches(e, f.section) for e in expected)]
    cr.fp = len(false_alarms)
    cr.details += [f"missed {e}" for e in expected if e not in hit]
    cr.details += [f"false alarm {f.section.id.split('::', 1)[-1]}" for f in false_alarms]
    per_section = case.get("checks", {})  # {"README.md::Heading": {"include": [...], "exclude": [...]}}
    for f in flagged:
        if not any(matches(e, f.section) for e in expected):
            continue
        spec = next((v for k, v in per_section.items() if matches(k, f.section)), {})
        inc = spec.get("include", case.get("must_include", []))
        exc = spec.get("exclude", case.get("must_exclude", []))
        fx = result.fix_for(f.section.id)
        if fx is None or not fx.new_text:
            continue
        if fx.mode == "auto":
            cr.auto += 1
        if inc or exc:
            cr.fix_checked += 1
            text = _strip_comments(fx.new_text)
            ok = all(s in text for s in inc) and not any(s in text for s in exc)
            cr.fix_ok += ok
            if not ok:
                cr.details.append(f"fix for {f.section.title} fails content check")
                cr.failed_fixes[f.section.title] = fx.new_text
    return cr


def run_case(case: dict, fixture: Path, cfg: Config, llm: LLM | None, embedder: Embedder | None
             ) -> CaseResult:
    tmp = Path(tempfile.mkdtemp(prefix=f"docsync-eval-{case['id']}-"))
    try:
        shutil.copytree(fixture, tmp, dirs_exist_ok=True)
        _git(tmp, "init", "-q", "-b", "main")
        _git(tmp, "add", "-A")
        _git(tmp, "commit", "-q", "-m", "base")
        for m in case["mutations"]:
            apply_mutation(tmp, case["id"], m)
        _git(tmp, "add", "-A")
        _git(tmp, "commit", "-q", "-m", "change")
        c = copy.deepcopy(cfg)
        c.root = str(tmp)
        c.docs, c.code = ["**/*.md"], ["**/*.py"]
        result = run_check(tmp, c, "HEAD~1", "HEAD", llm, embedder, verbose=False)
        return score_case(case, result, verified=llm is not None)
    except Exception as exc:  # keep going; report the case as failed
        return CaseResult(case["id"], case.get("description", ""), case.get("expected_stale", []),
                          [], error=f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _ratio(a: float, b: float) -> float:
    return a / b if b else 1.0


def summarize(results: list[CaseResult]) -> dict:
    tp, fp, fn = sum(r.tp for r in results), sum(r.fp for r in results), sum(r.fn for r in results)
    p, r = _ratio(tp, tp + fp), _ratio(tp, tp + fn)
    neg = [x for x in results if not x.expected]
    return {
        "cases": len(results), "tp": tp, "fp": fp, "fn": fn,
        "precision": round(p, 3), "recall": round(r, 3),
        "f1": round(_ratio(2 * p * r, p + r) if p + r else 0.0, 3),
        "negative_cases": len(neg), "negative_cases_clean": sum(1 for x in neg if x.fp == 0),
        "fixes_checked": sum(x.fix_checked for x in results), "fixes_correct": sum(x.fix_ok for x in results),
        "auto_fixes": sum(x.auto for x in results), "errors": sum(1 for x in results if x.error),
    }


def render_markdown(results: list[CaseResult], s: dict, llm: LLM | None) -> str:
    mode = f"{llm.name}/{llm.model}" if llm else "no LLM (suspect-level only: unverified link graph)"
    out = [f"# docsync evaluation — {mode}", "",
           f"| Metric | Value |\n|---|---|\n| Cases | {s['cases']} ({s['negative_cases']} negative) |\n"
           f"| True positives | {s['tp']} |\n| False positives | {s['fp']} |\n| False negatives | {s['fn']} |\n"
           f"| **Precision** | **{s['precision']:.0%}** |\n| **Recall** | **{s['recall']:.0%}** |\n"
           f"| F1 | {s['f1']:.2f} |\n"
           f"| Negative cases with zero false alarms | {s['negative_cases_clean']}/{s['negative_cases']} |\n"
           f"| Fix correctness (content checks) | {s['fixes_correct']}/{s['fixes_checked']} |\n"
           f"| Fixes eligible for auto-merge | {s['auto_fixes']} |"
           + (f"\n| LLM usage | {s['usage']['calls']} calls, {s['usage']['input_tokens']:,} in / "
              f"{s['usage']['output_tokens']:,} out tokens |" if "usage" in s else ""), "",
           "| Case | Expected | Flagged | TP | FP | FN | Notes |", "|---|---|---|---|---|---|---|"]
    for r in results:
        def short(ids):
            return ", ".join(i.split("::", 1)[-1].replace("Acme Client > ", "").replace("Acme Guide > ", "")
                             for i in ids) or "—"

        notes = r.error or "; ".join(r.details) or "✓"
        out.append(f"| `{r.id}` | {short(r.expected)} | {short(r.flagged)} | {r.tp} | {r.fp} | {r.fn} | {notes} |")
    return "\n".join(out) + "\n"


def run_eval(cfg: Config, llm: LLM | None, embedder: Embedder | None, *, cases_path: str | None = None,
             fixture: str | None = None, output: str | None = None, as_json: bool = False,
             only: list[str] | None = None) -> int:
    cases = json.loads(Path(cases_path or DATA / "cases.json").read_text())["cases"]
    if only:
        cases = [c for c in cases if c["id"] in only]
    fixture_dir = Path(fixture or DATA / "fixture")
    results = []
    for i, case in enumerate(cases, 1):
        print(f"[{i}/{len(cases)}] {case['id']}", file=sys.stderr, flush=True)
        results.append(run_case(case, fixture_dir, cfg, llm, embedder))
    s = summarize(results)
    if llm is not None:
        s["usage"] = {"calls": llm.usage.calls, "input_tokens": llm.usage.input_tokens,
                      "output_tokens": llm.usage.output_tokens}
    text = (json.dumps({"summary": s, "cases": [r.__dict__ for r in results]}, indent=2)
            if as_json else render_markdown(results, s, llm))
    if output:
        Path(output).write_text(text)
    else:
        print(text)
    return 0
