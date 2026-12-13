"""Render a CheckResult as terminal text, GitHub-flavoured markdown, or JSON."""

from __future__ import annotations

import json
import sys

from .detect import CheckResult, Finding

MARKER = "<!-- docsync-report -->"


def _link(f: Finding, repo: str | None, sha: str | None, server: str) -> str:
    s = f.section
    label = f"`{s.path}` › {s.title}"
    if repo and sha:
        return f"[{label}]({server}/{repo}/blob/{sha}/{s.path}#L{s.start_line}-L{s.end_line})"
    return f"{label} (line {s.start_line})"


def _changes_line(f: Finding) -> str:
    return "; ".join(c.label() for c in f.changes[:3]) + ("…" if len(f.changes) > 3 else "")


def summary_line(result: CheckResult, fix_pr: dict | None = None) -> str:
    c = result.counts()
    parts = [f"{c['checked']} section{'s' if c['checked'] != 1 else ''} checked"]
    if c["unverified"]:
        parts.append(f"{c['unverified']} unverified")
    else:
        parts.append(f"{c['accurate']} verified accurate")
    if c["auto_fixable"]:
        ref = f" ([#{fix_pr['number']}]({fix_pr['url']}))" if fix_pr else ""
        parts.append(f"{c['auto_fixable']} auto-fixed{ref}")
    if c["needs_review"]:
        parts.append(f"{c['needs_review']} flagged for review")
    if c["errors"]:
        parts.append(f"{c['errors']} errored")
    return " · ".join(parts)


def render_markdown(result: CheckResult, *, repo: str | None = None, sha: str | None = None,
                    server: str = "https://github.com", fix_pr: dict | None = None,
                    notes: list[str] | None = None) -> str:
    out = [MARKER, "## 📄 Doc Check Results", ""]
    if not result.findings:
        if result.changeset.changes:
            out.append(f"{len(result.changeset.changes)} semantic code change(s) found, "
                       "but no documentation references them. ✅")
        else:
            out.append("No semantic code changes that could affect documentation. ✅")
    else:
        out += [f"**{summary_line(result, fix_pr)}**", ""]

    fixed = [f for f in result.fixes if f.mode == "auto"]
    if fixed:
        where = f" in #{fix_pr['number']}" if fix_pr else ""
        out.append(f"### 🔧 Auto-fixed{where}")
        for fx in fixed:
            f = fx.finding
            out.append(f"- {_link(f, repo, sha, server)} — {fx.summary or f.reason} "
                       f"_(confidence {fx.confidence:.0%})_")
        out.append("")

    fixed_ids = {fx.finding.section.id for fx in fixed}
    review = [f for f in result.findings if f.stale and f.section.id not in fixed_ids]
    if review:
        out.append("### ⚠️ Needs human review")
        for f in review:
            out.append(f"- {_link(f, repo, sha, server)} — {f.reason or _changes_line(f)}")
            out.append(f"  - triggered by: {_changes_line(f)}")
            fx = result.fix_for(f.section.id)
            if fx and fx.diff:
                out += ["  <details><summary>Suggested draft (contains TODO markers)</summary>", "",
                        "  ```diff", *[f"  {l}" for l in fx.diff.splitlines()], "  ```", "  </details>"]
            elif fx and fx.issues:
                out.append(f"  - could not draft a fix: {'; '.join(fx.issues[:2])}")
        out.append("")

    unverified = [f for f in result.findings if f.verdict == "unverified"]
    if unverified:
        out.append("### 🔍 Unverified suspects (no LLM configured)")
        out += [f"- {_link(f, repo, sha, server)} — {_changes_line(f)}" for f in unverified]
        out.append("")

    errored = [f for f in result.findings if f.verdict == "error"]
    if errored:
        out.append("### ❗ Could not be checked")
        out += [f"- {_link(f, repo, sha, server)} — {f.error[:200]}" for f in errored]
        out.append("")

    ok = [f for f in result.findings if f.verdict == "accurate"]
    if ok:
        out.append(f"<details><summary>✅ {len(ok)} section(s) verified accurate</summary>\n")
        out += [f"- {_link(f, repo, sha, server)} — {f.reason}" for f in ok]
        out.append("\n</details>\n")

    if result.undocumented:
        out.append(f"<details><summary>📭 {len(result.undocumented)} new public API(s) not mentioned "
                   "in any docs</summary>\n")
        out += [f"- `{u.qualname}` ({u.path})" for u in result.undocumented[:20]]
        out.append("\n</details>\n")

    for n in [*result.notes, *(notes or [])]:
        out.append(f"> ℹ️ {n}")
    if result.skipped_sections:
        out.append(f"> ℹ️ {result.skipped_sections} lower-ranked suspect section(s) were skipped (limit reached).")
    foot = f"_docsync · {result.provider}"
    if result.model:
        foot += f"/{result.model}"
    if result.usage:
        foot += f" · {result.usage['calls']} LLM calls, {result.usage['input_tokens'] + result.usage['output_tokens']:,} tokens"
    out += ["", foot + "_"]
    return "\n".join(out).rstrip() + "\n"


def render_text(result: CheckResult, color: bool | None = None) -> str:
    color = sys.stdout.isatty() if color is None else color

    def c(code: str, s: str) -> str:
        return f"\033[{code}m{s}\033[0m" if color else s

    out = [c("1", f"docsync check  {result.base}..{result.head or 'WORKTREE'}"),
           f"  {len(result.changeset.changes)} semantic code changes in "
           f"{result.changeset.code_files_changed} code file(s)"]
    if not result.findings:
        out.append(c("32", "  ✓ no documentation is affected"))
    for f in result.findings:
        tag = {"stale": c("31", "STALE   "), "accurate": c("32", "ok      "),
               "unverified": c("33", "SUSPECT "), "error": c("35", "ERROR   ")}[f.verdict]
        conf = f" ({f.confidence:.0%})" if f.verdict in ("stale", "accurate") else ""
        out.append(f"  {tag} {f.section.path}:{f.section.start_line}  {f.section.title}{conf}")
        out.append(f"           {c('2', _changes_line(f))}")
        if f.reason and f.verdict != "unverified":
            out.append(f"           → {f.reason}")
        if f.error:
            out.append(f"           ! {f.error[:160]}")
        fx = result.fix_for(f.section.id)
        if fx:
            kind = {"auto": c("32", "auto-fix"), "draft": c("33", "draft"), "flag": c("31", "no fix")}[fx.mode]
            out.append(f"           fix: {kind} ({fx.confidence:.0%}) {fx.summary}")
            if fx.diff:
                out += ["             " + l for l in fx.diff.splitlines()]
    for u in result.undocumented:
        out.append(c("2", f"  new public API not in docs: {u.qualname} ({u.path})"))
    for n in result.notes:
        out.append(c("33", f"  note: {n}"))
    out.append("  " + summary_line(result))
    if result.usage:
        out.append(c("2", f"  {result.provider}/{result.model}: {result.usage['calls']} calls, "
                          f"{result.usage['input_tokens']:,} in / {result.usage['output_tokens']:,} out tokens"))
    return "\n".join(out)


def render_json(result: CheckResult) -> str:
    return json.dumps(result.to_dict(), indent=2)
