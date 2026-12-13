# docsync

**Self-healing technical documentation.** docsync watches your code changes, works out which
documentation they made inaccurate, and either opens a pull request with the corrected docs or
flags the section for a human. It runs as a **CLI** and as a **GitHub Action**, and works with
**any LLM**: Claude, OpenAI, OpenRouter, Ollama, or any OpenAI-compatible endpoint.

```
  PR changes code
        │
        ▼
  parse diff → semantic changes ──► drop noise (comments, whitespace, docstrings, tests, moves)
        │
        ▼
  link graph: code chunk ⇄ doc section   (name matches + similarity)
        │
        ▼
  suspect sections ──► LLM: "is this section now wrong?" (+ why, + confidence)
        │
        ▼
  repair ──► deterministic checks ──► second LLM pass as quality gate
        │
        ├── simple + high confidence ──► fix PR stacked on your feature branch
        └── complex / low confidence ──► draft with TODO markers, flagged on the PR
```

## Install

Python 3.11+ is required. The only hard dependency is `httpx`; there are no vendor SDKs.
The package is published on PyPI as **`docsync-ai`**; the command it installs is `docsync`.

```bash
uv tool install docsync-ai        # as a global command (recommended)
#   or: pipx install docsync-ai
#   or: pip install docsync-ai

# latest development version
uv tool install "git+https://github.com/rk-vashista/docsync"
```

Add the `embeddings` extra (`pip install "docsync-ai[embeddings]"`) only if you plan to use API embeddings.
Check it worked with `docsync --version` and `docsync providers`.

## Using it

### From the command line

```bash
export OPENROUTER_API_KEY=...       # or ANTHROPIC_API_KEY / OPENAI_API_KEY (see providers below)
cd your-repo
git checkout my-feature-branch      # a branch with code changes

docsync check --base main           # which docs did my changes make stale?
docsync check --base main --fix     # also apply the safe fixes to your working tree
git diff                            # review them like any other change
```

Add `--no-llm` to try it without any API key (it lists suspect sections but cannot verify them).

### As a GitHub Action

1. **Add your API key as a secret.** In the repo: *Settings → Secrets and variables → Actions →
   New repository secret*. Name it `OPENROUTER_API_KEY` (or `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`).
2. **Let Actions open pull requests.** *Settings → Actions → General → Workflow permissions*: choose
   *Read and write permissions* and tick *Allow GitHub Actions to create and approve pull requests*.
3. **Add the workflow.** Create `.github/workflows/docsync.yml` (or run
   `docsync init --action rk-vashista/docsync@main` to write it):

   ```yaml
   name: Docs check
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
         - uses: rk-vashista/docsync@main        # pin a tag once you want a fixed version
           with:
             provider: openrouter
             model: anthropic/claude-haiku-5.5
             llm-api-key: ${{ secrets.OPENROUTER_API_KEY }}
             dry-run: "true"               # comment only; remove once you trust it
   ```

4. **Try it.** Open a pull request that changes something your docs describe (a default value, a
   parameter name, a CLI flag). After a minute a *Doc Check Results* comment appears on the PR
   listing each affected section with a link and the reason.
5. **Turn on fixes.** Remove `dry-run`. On the next push docsync opens a second PR, targeting your
   feature branch, with the corrected docs. Review it and merge it into your branch like any
   other change; sections it was unsure about stay as drafts in the comment.

**While the docsync repo is private:** the Action can only be used from your other *private* repos,
and only after you open access in the docsync repo (*Settings → Actions → General → Access →
Accessible from repositories owned by the user*). Reference it by branch (`@main`) until you push a
release tag. Public repos can only use it once docsync itself is public. Details are in
[`docs/PUBLISHING.md`](docs/PUBLISHING.md).

## CLI reference

```bash
docsync check                       # compare HEAD with the merge-base of main
docsync check --base main --fix     # also write high-confidence fixes into your working tree
docsync check --worktree            # include uncommitted changes
docsync check --no-llm              # list suspect sections only, no API calls
docsync check --format markdown     # the same report the Action posts on PRs
docsync check --format json         # machine-readable
```

Example output (illustrative):

```
docsync check  a1b2c3d..HEAD
  2 semantic code changes in 1 code file(s)
  STALE    README.md:21  Acme Client > Configuration (96%)
           `ClientConfig.timeout` signature changed
           → The table and the text still say the default timeout is 30 seconds; it is now 10.
           fix: auto-fix (95%) default timeout is now 10 seconds
  ok       docs/guide.md:3  Acme Guide > Timeouts and retries (90%)
  1 sections checked · 1 verified accurate · 1 auto-fixed
```

Other commands: `docsync index` (write the link graph to `.docsync/graph.json`), `docsync links
<symbol>` (inspect what links to what), `docsync init` (starter config + workflow), `docsync
providers`, `docsync eval`.

## Choosing an LLM provider

docsync is provider-agnostic. `provider = "auto"` (the default) picks whichever key is in the
environment (`ANTHROPIC_API_KEY`, then `OPENAI_API_KEY`, then `OPENROUTER_API_KEY`).

| Provider | Flag | Key env var | Default model |
|---|---|---|---|
| Anthropic (Claude) | `--provider anthropic` | `ANTHROPIC_API_KEY` | `claude-sonnet-5-5` |
| OpenAI | `--provider openai` | `OPENAI_API_KEY` | `gpt-4o` |
| OpenRouter | `--provider openrouter` | `OPENROUTER_API_KEY` | `openai/gpt-4o` |
| Ollama (local) | `--provider ollama --model llama3.1` | none | (set `--model`) |
| Groq, Gemini, Mistral, DeepSeek, Together | `--provider groq --model ...` | `GROQ_API_KEY`, ... | (set `--model`) |
| Anything OpenAI-compatible (vLLM, LM Studio, LiteLLM, ...) | `--provider custom --base-url URL --model NAME` | `DOCSYNC_API_KEY` | (set `--model`) |

```bash
docsync check --provider openrouter --model anthropic/claude-sonnet-4.5
docsync check --provider custom --base-url http://localhost:8000/v1 --model my-model
```

`DOCSYNC_API_KEY` works for every provider and wins over the provider-specific variable. Model
names change often; pass `--model` explicitly if a default is retired. Run `docsync providers` to
see what is configured.

**Embeddings** only decide which doc sections are *suspects* (the LLM makes the final call). The
default is a local, free, identifier-aware TF-IDF, so a Claude-only setup needs no second key and
no extra data leaves your machine. To use API embeddings: `--embeddings openai` (or `openrouter`,
`ollama`, `custom`).

## GitHub Action

```yaml
# .github/workflows/docsync.yml
name: Docs check
on:
  pull_request:
    paths-ignore: ["**/*.md"]

permissions:
  contents: write         # push the docs-fix branch
  pull-requests: write    # open the fix PR and post the summary comment

jobs:
  docsync:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0                                   # needed to diff against the base
          ref: ${{ github.event.pull_request.head.sha }}   # docs fixes apply cleanly to the PR head
      - uses: rk-vashista/docsync@main
        with:
          provider: anthropic              # or openai, openrouter, ollama, custom, ...
          llm-api-key: ${{ secrets.ANTHROPIC_API_KEY }}
```

Replace `rk-vashista/docsync` with the repository that holds docsync. More examples are in
[`examples/`](examples).

**What happens on each PR**

1. docsync finds the semantic code changes and the doc sections that reference them.
2. It posts (and on later pushes *updates*) one summary comment, e.g. *"3 sections checked · 1
   verified accurate · 1 auto-fixed ([#42](#)) · 1 flagged for review"*, with links to every
   section and collapsible diffs for drafts.
3. For simple, high-confidence fixes it pushes `docsync/pr-<n>` and opens a PR **targeting your
   feature branch** (not `main`), so the doc fix merges together with the code change. Re-runs
   update the same branch and PR.
4. Complex or low-confidence cases are never auto-fixed: you get a draft with `TODO(docsync)`
   markers in the comment.

**Inputs**

| Input | Default | Purpose |
|---|---|---|
| `provider`, `model`, `base-url`, `llm-api-key` | `auto` | LLM selection (see above) |
| `confidence-threshold` | `0.85` | Auto-fix at or above this confidence; otherwise draft + flag |
| `dry-run` | `false` | Comment only; never push or open PRs. A good first setting. |
| `auto-merge` | `false` | Merge the fix PR into the feature branch automatically (never into your default branch) |
| `fail-on-stale` | `false` | Fail the job if stale docs remain that were not auto-fixed |
| `docs`, `code`, `exclude` | markdown / py,ts,js | Glob lists (comma or newline separated) |
| `max-sections` | `25` | Cost cap: suspect sections verified per run |
| `embeddings-provider`, `embeddings-model` | `lexical` | Similarity linking |
| `config-path`, `base`, `github-token` | | Advanced |

**Outputs:** `stale-sections`, `corrections-generated`, `auto-fixed`, `flagged-sections`,
`fix-pr-url`.

**Things to know**

- Enable *Settings → Actions → General → "Allow GitHub Actions to create and approve pull
  requests"*, or fix PRs cannot be opened (the comment and job summary still work).
- PRs opened with the default `GITHUB_TOKEN` do not trigger other workflows. Use a PAT or GitHub
  App token via `github-token` if your fix PRs need CI.
- **Fork PRs** receive no secrets and a read-only token, so there is no LLM key and nothing can be
  pushed. docsync detects this, still lists suspects in the job summary, and says why.
- docsync ignores PRs from `docsync/*` branches, so its own fix PR never triggers a loop.
- The Action is a Docker action; the image is built from this repo's `Dockerfile` on first use.

## Configuration

Optional `.docsync.toml` (or `[tool.docsync]` in `pyproject.toml`). `docsync init` writes one.

```toml
[docsync]
docs = ["README.md", "docs/**/*.md"]
exclude = ["vendor/**"]

[docsync.llm]
provider = "anthropic"
model = "claude-sonnet-5-5"

[docsync.embeddings]
provider = "lexical"

[docsync.detect]
max_sections = 25            # cost cap
max_changes_per_section = 6
max_context_chars = 6000     # code sent per changed chunk

[docsync.repair]
confidence_threshold = 0.85
max_attempts = 2             # rewrite attempts if the quality gate objects
max_changed_ratio = 0.6      # reject rewrites that touch more than this share of a section
```

Precedence: CLI flags > Action inputs > environment (`DOCSYNC_PROVIDER`, `DOCSYNC_MODEL`,
`DOCSYNC_BASE_URL`, `DOCSYNC_API_KEY`) > config file > defaults.

## How it decides

**Chunks and sections.** Python is parsed with `ast` into functions, methods, classes, dataclass
fields, constants, `@app.get(...)` endpoints and argparse arguments/subcommands. TypeScript and
JavaScript get a lighter scanner for top-level functions, classes, interfaces, types and enums.
Markdown is split by heading; each section records the identifiers, flags and constants it
mentions. Every chunk has a stable id (`path::qualname`).

**Noise filter.** Each chunk has a *signature hash* and a *semantic hash* (AST without comments,
whitespace or docstrings). Comment, whitespace and docstring-only edits, test files, and code
moved between files produce **zero** LLM calls. Pure renames are recognised as renames.

**Link graph.** A doc section links to a chunk when it mentions it by qualified name (score 1.0),
by a unique simple name (0.9), or by an ambiguous one (0.55); similarity links are added on top.
The graph is rebuilt from your checkout on every run (it is cheap), and `docsync index` writes it
to JSON for inspection.

**Verification and repair.** One LLM call per suspect section decides stale or not, with a reason,
confidence, and whether the fix is `simple` (renamed symbol, changed default, new signature) or
`complex`. Repairs rewrite only the stale parts, then pass deterministic checks (heading intact,
balanced fences, no invented identifiers, bounded change size) and a second LLM pass (accurate,
preserved correct parts, consistent style). A fix is auto-applied only if it is `simple`, passes
every check, has no open TODOs, and meets the confidence threshold. Everything else becomes a draft.

## Accuracy

`docsync eval` builds a small fixture project, applies 22 known mutations (14 that make docs stale,
8 that must not) to git history, runs the full pipeline, and reports precision, recall and fix
correctness. Run it yourself against any provider:

```bash
docsync eval --provider openrouter --model anthropic/claude-haiku-5.5 -o eval.md
```

Results on the bundled fixture (v0.1.1, one run each, via OpenRouter):

| | No LLM (link graph only) | `anthropic/claude-haiku-5.5` | `mistralai/mistral-small-3.2-24b-instruct` |
|---|---|---|---|
| Stale sections found (recall) | 19/19 (100%) | 19/19 (100%) | 19/19 (100%) |
| Precision | 73% | **100%** | 83% |
| Negative cases with zero false alarms | 6/8 | 8/8 | 8/8 |
| Fix content checks passed | n/a | 18/18 | 18/18 |
| Fixes eligible for auto-merge | n/a | 16 | 16 |
| LLM usage | none | 70 calls, 60k in / 16k out tokens | 79 calls, 44k in / 6k out tokens |
| Approx. cost of the whole run | $0 | under 2 cents | under 1 cent |

How to read this:

- **The LLM verification stage is what makes it precise.** The link graph alone over-flags (for
  example a loop rewritten as a comprehension, or a Quickstart that calls a function whose default
  changed). Verification removes those; the cheaper model removes most but not all.
- **It is a small, synthetic benchmark.** 22 hand-written mutations on one small Python project is
  enough to catch regressions and compare models, not to claim real-world accuracy.
- **A real-repository check.** The Action was installed on a fork of
  [`httpx`](https://github.com/encode/httpx) and run on three pull requests with Claude Haiku 5.5.
  Raising the default timeout from 5 to 10 seconds: all 3 stale places across 2 files were
  auto-fixed correctly (including one that wrote the number as "five seconds"), 1 more section was
  held for review, and 2 unrelated sections were correctly cleared. Changing the pool limits
  (100 to 200, 20 to 40): the documented defaults were fixed correctly. A pure variable rename
  produced no flags and no fix PR. This is three scenarios on one project, not a statistically
  meaningful sample, but it found three real bugs that the fixture could not, all fixed in 0.1.1.
- **LLM output varies between runs and between models.** Earlier runs produced a rewrite with an
  unjustified added sentence (the repair gate sent it to a draft), and one model copied the
  prompt's own delimiter tags into its answer (now stripped). Run-to-run differences like these are
  why only simple, checked, high-confidence fixes are ever applied automatically.
- The content checks are string-based (required and forbidden phrases per section), so they
  measure whether the fix says the right thing, not whether it reads well.

## Limitations

- Linking relies on docs naming the things they describe. Prose that never names a symbol is only
  caught by similarity, which is weaker.
- New features are not auto-documented; docsync lists new public APIs that no doc mentions.
- Markdown (`.md`, `.mdx`) only. No reStructuredText, no docstring-generated docs.
- TypeScript/JavaScript support is lighter than Python (no class members, no nested declarations).
- Untracked files are not part of `--worktree` comparisons; `git add` them first.
- Code snippets and doc sections are sent to the LLM provider you choose. Use a local provider
  (`ollama`/`custom`) if that is not acceptable.

## Development

```bash
uv venv && uv pip install -e ".[dev,embeddings]"
pytest            # 80+ tests; offline, LLM and GitHub are faked
ruff check src tests
docker build -t docsync .
```

## Publishing

Maintainer notes (making the repo public, Marketplace listing, optional PyPI) are in
[`docs/PUBLISHING.md`](docs/PUBLISHING.md).

## License

MIT
