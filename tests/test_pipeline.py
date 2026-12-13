import pytest
from conftest import APP_PY, README, FakeLLM, commit, section_from_prompt

from docsync.detect import run_check
from docsync.embeddings import LexicalEmbedder
from docsync.repair import apply_fixes, check_candidate

NEW_APP = APP_PY.replace("timeout=30", "timeout=10")


def fixer(user):
    sec = section_from_prompt(user)
    return {"updated_section": sec.replace("30 seconds", "10 seconds"), "confidence": 0.95,
            "summary": "default timeout is now 10 seconds", "todos": []}


@pytest.fixture
def project(repo):
    root = repo({"app.py": APP_PY, "README.md": README})
    commit(root, {"app.py": NEW_APP})
    return root


def check(root, cfg, llm, **kw):
    return run_check(root, cfg, "HEAD~1", "HEAD", llm, LexicalEmbedder(), verbose=False, **kw)


def test_stale_detected_and_autofixed(project, cfg):
    llm = FakeLLM(repair=fixer)
    res = check(project, cfg, llm)
    assert [f.section.title for f in res.findings] == ["App > Usage"]  # 'Other' is not linked
    assert res.findings[0].stale
    fx = res.fixes[0]
    assert fx.mode == "auto" and "10 seconds" in fx.new_text and "30 seconds" not in fx.new_text
    assert "-Call `connect(host)` to open a connection. It waits 30 seconds by default." in fx.diff
    changed = apply_fixes(project, res.fixes)
    assert changed == ["README.md"]
    text = (project / "README.md").read_text()
    assert "10 seconds" in text and "## Other" in text and text.endswith("\n")
    assert llm.count("documentation auditor") == 1 and llm.count("technical writer") == 1
    assert llm.count("quality gate") == 1


def test_not_stale_means_no_repair(project, cfg):
    llm = FakeLLM(verify=lambda u: {"stale": False, "confidence": 0.9, "reason": "still true"}, repair=fixer)
    res = check(project, cfg, llm)
    assert res.counts()["accurate"] == 1 and res.fixes == []
    assert llm.count("technical writer") == 0


def test_complex_change_becomes_draft_with_todo(project, cfg):
    llm = FakeLLM(verify=lambda u: {"stale": True, "confidence": 0.9, "change_type": "complex",
                                    "reason": "semantics changed"}, repair=fixer)
    res = check(project, cfg, llm)
    fx = res.fixes[0]
    assert fx.mode == "draft"
    assert "TODO(docsync)" in fx.new_text and fx.new_text.splitlines()[0] == "## Usage"
    assert apply_fixes(project, res.fixes, ("auto",)) == []  # drafts never auto-applied
    assert apply_fixes(project, res.fixes, ("auto", "draft")) == ["README.md"]


def test_low_confidence_is_draft(project, cfg):
    llm = FakeLLM(repair=lambda u: {**fixer(u), "confidence": 0.5})
    assert check(project, cfg, llm).fixes[0].mode == "draft"


def test_validator_rejection_retries_then_drafts(project, cfg):
    bad = lambda u: {"accurate": False, "preserved_correct_parts": True, "style_consistent": True,  # noqa: E731
                     "confidence": 0.9, "issues": ["still says 30"]}
    llm = FakeLLM(repair=fixer, validate=bad)
    fx = check(project, cfg, llm).fixes[0]
    assert fx.mode == "draft" and fx.attempts == 2 and "still says 30" in fx.issues
    assert llm.count("technical writer") == 2  # retried once with feedback
    assert any("Problems with your previous attempt" in u for _, u in llm.calls)


def test_second_attempt_can_succeed(project, cfg):
    state = {"n": 0}

    def val(u):
        state["n"] += 1
        ok = state["n"] > 1
        return {"accurate": ok, "preserved_correct_parts": True, "style_consistent": True,
                "confidence": 0.95, "issues": [] if ok else ["bad"]}

    fx = check(project, cfg, FakeLLM(repair=fixer, validate=val)).fixes[0]
    assert fx.mode == "auto" and fx.attempts == 2


def test_hallucinated_identifier_blocked_before_llm_validation(project, cfg):
    llm = FakeLLM(repair=lambda u: {"updated_section": section_from_prompt(u).replace(
        "`connect(host)`", "`connect_securely(host)`"), "confidence": 0.99, "summary": "x"})
    fx = check(project, cfg, llm).fixes[0]
    assert fx.mode == "draft" and any("connect_securely" in i for i in fx.issues)
    assert llm.count("quality gate") == 0  # the cheap deterministic check rejects it first


def test_no_llm_lists_unverified_suspects(project, cfg):
    res = check(project, cfg, None)
    assert [f.verdict for f in res.findings] == ["unverified"] and res.fixes == []
    assert any("No LLM" in n for n in res.notes)


def test_llm_error_is_reported_not_raised(project, cfg):
    class Boom(FakeLLM):
        def complete(self, *a, **k):
            from docsync.llm import LLMError
            raise LLMError("boom")

    res = check(project, cfg, Boom())
    assert res.findings[0].verdict == "error" and "boom" in res.findings[0].error


def test_no_semantic_change_short_circuits(repo, cfg):
    root = repo({"app.py": APP_PY, "README.md": README})
    commit(root, {"app.py": APP_PY.replace("Connect to a host.", "Open a connection.")})
    llm = FakeLLM()
    res = check(root, cfg, llm)
    assert res.findings == [] and llm.calls == []


def test_undocumented_new_api_reported(repo, cfg):
    root = repo({"app.py": APP_PY, "README.md": README})
    commit(root, {"app.py": APP_PY + "\n\ndef brand_new():\n    return 3\n"})
    res = check(root, cfg, FakeLLM())
    assert [u.qualname for u in res.undocumented] == ["brand_new"] and res.findings == []


def test_section_edited_in_pr_is_flagged_to_llm(repo, cfg):
    root = repo({"app.py": APP_PY, "README.md": README})
    commit(root, {"app.py": NEW_APP, "README.md": README.replace("30 seconds", "10 seconds")})
    llm = FakeLLM(verify=lambda u: {"stale": False, "confidence": 0.9, "reason": "ok"})
    res = check(root, cfg, llm)
    assert res.findings[0].edited_in_pr
    assert "already edited in this pull request" in llm.calls[0][1]


def test_max_sections_limit(repo, cfg):
    docs = "# D\n\n" + "".join(f"## S{i}\n\nuse `connect()` {i}\n\n" for i in range(5))
    root = repo({"app.py": APP_PY, "README.md": docs})
    commit(root, {"app.py": NEW_APP})
    cfg.detect.max_sections = 2
    res = check(root, cfg, FakeLLM(repair=fixer), repair=False)
    assert len(res.findings) == 2 and res.skipped_sections == 3


def test_apply_skips_when_file_changed_underneath(project, cfg):
    res = check(project, cfg, FakeLLM(repair=fixer))
    (project / "README.md").write_text("# App\n\n## Usage\n\nsomething else entirely\n")
    assert apply_fixes(project, res.fixes) == ["README.md"]
    assert res.fixes[0].mode == "flag"
    assert "something else entirely" in (project / "README.md").read_text()


def test_check_candidate_guards():
    old = "## Usage\n\nCall `connect(host)` now.\n"
    assert check_candidate(old, "## Usage\n\nCall `connect(host)` later.\n", True, {"connect"}, 0.6) == []
    assert "heading" in check_candidate(old, "## Changed\n\nx\n", True, {"connect"}, 0.6)[0]
    assert any("fences" in p for p in check_candidate(old, "## Usage\n\n```python\nx\n", True, set(), 0.6))
    assert any("does not exist" in p for p in check_candidate(old, "## Usage\n\nCall `made_up_fn()`.\n", True, {"connect"}, 0.6))
    assert check_candidate(old, "", True, set(), 0.6) == ["rewrite is empty"]
    big_old = "## T\n" + "\n".join(f"line {i}" for i in range(10))
    big_new = "## T\n" + "\n".join(f"other {i}" for i in range(10))
    assert any("only the stale parts" in p for p in check_candidate(big_old, big_new, True, set(), 0.6))


def test_model_text_is_flattened_before_it_enters_docs():
    """Regression (found testing on httpx): stray newlines in a model's reason created a 40-line TODO."""
    from docsync.detect import Finding, squash
    from docsync.models import DocSection
    from docsync.repair import add_todo_markers

    assert squash("a\n\n\n  b\tc --> d") == "a b c -> d"
    sec = DocSection(id="x::T", path="x.md", heading_path=["T"], level=1, content="# T\nbody",
                     start_line=1, end_line=2, refs=[], content_hash="")
    f = Finding(sec, [], [], "stale", 0.9, reason="no\n\n\n\nlonger --> matches")
    out = add_todo_markers("# T\nbody", f, [], True)
    assert out.splitlines()[1] == "<!-- TODO(docsync): no longer -> matches -->" and len(out.splitlines()) == 3


def test_clean_section_unwraps_echoed_delimiters_and_fences():
    """Regression: Mistral echoed the prompt's <section> tags, so every rewrite failed the heading check."""
    from docsync.repair import _clean_section

    body = "## Config\n\nText with `x`.\n"
    assert _clean_section(f"<section>\n{body}</section>") == body.strip("\n")
    assert _clean_section(f"```markdown\n{body}```") == body.strip("\n")
    assert _clean_section(f"```md\n<section>\n{body}</section>\n```") == body.strip("\n")
    assert _clean_section(body) == body.strip("\n")
    inner = "## A\n\n```python\nx = 1\n```"  # a section that merely contains a fenced block is untouched
    assert _clean_section(inner) == inner
