"""docsync command line interface."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import load_config
from .detect import run_check
from .gitutil import Git, GitError
from .graph import Graph
from .llm import PRESETS, LLMError, detect_provider
from .repair import apply_fixes
from .report import render_json, render_markdown, render_text
from .runtime import build_embedder, build_llm
from .scan import scan

CONFIG_TEMPLATE = '''# docsync configuration. Everything here is optional.
[docsync]
docs = ["README.md", "docs/**/*.md"]      # which markdown files count as documentation
# code = ["src/**/*.py"]                  # which source files to analyse (default: all .py/.ts/.js)
# exclude = ["vendor/**"]

[docsync.llm]
provider = "auto"       # auto | anthropic | openai | openrouter | ollama | groq | gemini | custom | none
# model = "claude-sonnet-5-5"
# base_url = ""         # for provider = "custom" (any OpenAI-compatible endpoint)
# The API key is read from the environment: ANTHROPIC_API_KEY, OPENAI_API_KEY,
# OPENROUTER_API_KEY, or DOCSYNC_API_KEY for anything else.

[docsync.embeddings]
provider = "lexical"    # lexical (local, free, default) | openai | openrouter | ollama | custom | none
# model = "text-embedding-3-small"

[docsync.repair]
confidence_threshold = 0.85   # simple fixes at/above this confidence are auto-applied
'''

WORKFLOW_TEMPLATE = '''name: Docs check
on:
  pull_request:
    paths-ignore: ["**/*.md"]

permissions:
  contents: write
  pull-requests: write

jobs:
  docsync:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
          ref: ${{ github.event.pull_request.head.sha }}
      - uses: {action}
        with:
          provider: anthropic            # or openai, openrouter, ollama, custom ...
          llm-api-key: ${{ secrets.ANTHROPIC_API_KEY }}
'''


def _err(msg: str) -> int:
    print(f"docsync: error: {msg}", file=sys.stderr)
    return 2


def add_llm_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("LLM")
    g.add_argument("--provider", help="anthropic | openai | openrouter | ollama | groq | gemini | custom | none")
    g.add_argument("--model", help="model name for the chosen provider")
    g.add_argument("--base-url", help="API base URL (for custom / OpenAI-compatible servers)")
    g.add_argument("--no-llm", action="store_true", help="list suspect sections only; do not call any LLM")
    g.add_argument("--embeddings", dest="embeddings_provider", metavar="PROVIDER",
                   help="lexical (default) | openai | openrouter | ollama | custom | none")


def apply_common(cfg, args) -> None:
    if getattr(args, "embeddings_provider", None):
        cfg.embeddings.provider = args.embeddings_provider
    if getattr(args, "docs", None):
        cfg.docs = args.docs
    if getattr(args, "threshold", None) is not None:
        cfg.repair.confidence_threshold = args.threshold


# ------------------------------------------------------------------ commands


def cmd_check(args) -> int:
    root = Path(args.root).resolve()
    git = Git(root)
    if not git.is_repo():
        return _err(f"{root} is not a git repository")
    cfg = load_config(root, args.config)
    apply_common(cfg, args)
    try:
        llm = build_llm(cfg, provider=args.provider, model=args.model, base_url=args.base_url,
                        no_llm=args.no_llm)
        embedder = build_embedder(cfg, root)
        if llm is None and not args.no_llm:
            print("docsync: no LLM configured (set ANTHROPIC_API_KEY / OPENAI_API_KEY / "
                  "OPENROUTER_API_KEY or use --provider); showing unverified suspects only.",
                  file=sys.stderr)
        base = args.base or git.default_base()
        head = None if args.worktree else args.head
        result = run_check(root, cfg, base, head, llm, embedder, repair=not args.no_repair,
                           verbose=not args.quiet)
    except (LLMError, GitError) as exc:
        return _err(str(exc))

    applied: list[str] = []
    if args.fix or args.apply_drafts:
        if args.head not in (None, "HEAD") and not args.worktree:
            return _err("--fix needs the head to be checked out (use --head HEAD or --worktree)")
        modes = ("auto", "draft") if args.apply_drafts else ("auto",)
        applied = apply_fixes(root, result.fixes, modes)

    text = {"text": render_text, "markdown": render_markdown, "json": render_json}[args.format](result)
    if args.output:
        Path(args.output).write_text(text + "\n")
    else:
        print(text)
    if applied:
        print(f"docsync: updated {', '.join(applied)}", file=sys.stderr)
    counts = result.counts()
    unresolved = counts["stale"] - (counts["auto_fixable"] if applied else 0)
    return 1 if args.fail_on_stale and unresolved > 0 else 0


def cmd_index(args) -> int:
    root = Path(args.root).resolve()
    cfg = load_config(root, args.config)
    apply_common(cfg, args)
    try:
        embedder = build_embedder(cfg, root)
    except LLMError as exc:
        return _err(str(exc))
    corpus = scan(root, cfg)
    graph = Graph.build(corpus.chunks, corpus.sections, embedder, cfg.embeddings.threshold,
                        cfg.embeddings.top_k, cfg.detect.min_name_score)
    out = Path(args.output or root / ".docsync" / "graph.json")
    graph.save(out)
    print(f"indexed {len(corpus.chunks)} code chunks, {len(corpus.sections)} doc sections, "
          f"{len(graph.links)} links -> {out}")
    return 0


def cmd_links(args) -> int:
    root = Path(args.root).resolve()
    cfg = load_config(root, args.config)
    apply_common(cfg, args)
    corpus = scan(root, cfg)
    graph = Graph.build(corpus.chunks, corpus.sections, build_embedder(cfg, root),
                        cfg.embeddings.threshold, cfg.embeddings.top_k, cfg.detect.min_name_score)
    q = args.query.lower()
    hit = False
    for c in graph.chunks.values():
        if q in c.id.lower():
            hit = True
            print(f"{c.kind} {c.id}")
            for s, l in graph.sections_for(c.id):
                print(f"  -> {s.id}  ({l.via}, {l.score:.2f}, {', '.join(l.matched)})")
    for s in graph.sections.values():
        if q in s.id.lower():
            hit = True
            print(f"section {s.id}")
            for c, l in graph.chunks_for(s.id):
                print(f"  <- {c.id}  ({l.via}, {l.score:.2f}, {', '.join(l.matched)})")
    if not hit:
        print("no matching chunk or section")
    return 0 if hit else 1


def cmd_init(args) -> int:
    root = Path(args.root).resolve()
    wrote = []
    workflow = WORKFLOW_TEMPLATE.replace("{action}", args.action)
    for rel, text in ((".docsync.toml", CONFIG_TEMPLATE), (".github/workflows/docsync.yml", workflow)):
        p = root / rel
        if p.exists() and not args.force:
            print(f"skip {rel} (exists; use --force)")
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        wrote.append(rel)
    for w in wrote:
        print(f"wrote {w}")
    print("Next: add an API key secret (e.g. ANTHROPIC_API_KEY) and open a pull request.")
    return 0


def cmd_providers(args) -> int:
    import os

    detected = detect_provider()
    print(f"{'provider':<12} {'API key env':<22} {'default model':<24} base url")
    for name, p in PRESETS.items():
        key = p.key_env if p.needs_key else f"{p.key_env} (optional)"
        mark = "*" if name == detected else " "
        have = "set" if os.environ.get(p.key_env) else "-"
        print(f"{mark}{name:<11} {key:<22} {p.default_model or '(pass --model)':<24} {p.base_url or '(pass --base-url)'}  [{have}]")
    print("\n* = auto-detected from the environment. Any OpenAI-compatible server works via "
          "--provider custom --base-url URL --model NAME (key: DOCSYNC_API_KEY).")
    return 0


def cmd_eval(args) -> int:
    from .evalharness import run_eval

    root = Path(args.root).resolve()
    cfg = load_config(root, args.config)
    apply_common(cfg, args)
    try:
        llm = build_llm(cfg, provider=args.provider, model=args.model, base_url=args.base_url,
                        no_llm=args.no_llm)
        embedder = build_embedder(cfg, root)
    except LLMError as exc:
        return _err(str(exc))
    return run_eval(cfg, llm, embedder, cases_path=args.cases, fixture=args.fixture,
                    output=args.output, as_json=args.format == "json", only=args.only)


def cmd_action(args) -> int:
    from .action import run_action

    return run_action()


# ------------------------------------------------------------------ parser


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="docsync", description="Self-healing technical documentation.")
    p.add_argument("--version", action="version", version=f"docsync {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    def common(sp):
        sp.add_argument("--root", default=".", help="repository root (default: .)")
        sp.add_argument("--config", help="path to .docsync.toml")

    c = sub.add_parser("check", help="find docs made stale by a code change (and fix them)")
    common(c)
    c.add_argument("--base", help="base ref to diff against (default: merge-base with main)")
    c.add_argument("--head", default="HEAD", help="head ref (default: HEAD)")
    c.add_argument("--worktree", action="store_true", help="compare base against the working tree, "
                   "including uncommitted changes")
    c.add_argument("--fix", action="store_true", help="write high-confidence fixes into the working tree")
    c.add_argument("--apply-drafts", action="store_true",
                   help="also write low-confidence drafts (with TODO markers) into the working tree")
    c.add_argument("--no-repair", action="store_true", help="detect only; do not generate corrections")
    c.add_argument("--threshold", type=float, help="auto-fix confidence threshold (default 0.85)")
    c.add_argument("--docs", nargs="+", help="doc globs overriding config")
    c.add_argument("--format", choices=["text", "markdown", "json"], default="text")
    c.add_argument("--output", "-o", help="write the report to a file")
    c.add_argument("--fail-on-stale", action="store_true", help="exit 1 if stale docs remain")
    c.add_argument("--quiet", "-q", action="store_true")
    add_llm_args(c)
    c.set_defaults(fn=cmd_check)

    i = sub.add_parser("index", help="build the code-to-docs link graph (JSON)")
    common(i)
    i.add_argument("--output", "-o", help="where to write graph.json (default .docsync/graph.json)")
    i.add_argument("--embeddings", dest="embeddings_provider", metavar="PROVIDER")
    i.set_defaults(fn=cmd_index)

    l = sub.add_parser("links", help="show which docs link to a symbol (or vice versa)")
    common(l)
    l.add_argument("query", help="substring of a chunk id (e.g. Client.get_user) or a section title")
    l.add_argument("--embeddings", dest="embeddings_provider", metavar="PROVIDER")
    l.set_defaults(fn=cmd_links)

    n = sub.add_parser("init", help="write a starter .docsync.toml and GitHub workflow")
    common(n)
    n.add_argument("--force", action="store_true")
    n.add_argument("--action", default="rk-vashista/docsync@main",
                   help="the `uses:` reference of the published Action (default: rk-vashista/docsync@main)")
    n.set_defaults(fn=cmd_init)

    pr = sub.add_parser("providers", help="list supported LLM providers and which are configured")
    pr.set_defaults(fn=cmd_providers)

    e = sub.add_parser("eval", help="measure precision/recall on the bundled mutation test-suite")
    common(e)
    e.add_argument("--cases", help="cases.json (default: bundled)")
    e.add_argument("--fixture", help="fixture project directory (default: bundled)")
    e.add_argument("--only", nargs="+", help="run only these case ids")
    e.add_argument("--format", choices=["markdown", "json"], default="markdown")
    e.add_argument("--output", "-o")
    e.add_argument("--threshold", type=float)
    add_llm_args(e)
    e.set_defaults(fn=cmd_eval)

    a = sub.add_parser("action", help="GitHub Action entrypoint (reads the workflow environment)")
    a.set_defaults(fn=cmd_action)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        return 130
    except (GitError, LLMError) as exc:
        return _err(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
