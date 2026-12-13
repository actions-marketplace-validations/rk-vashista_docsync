import json
import os
import subprocess

import httpx
import pytest
from conftest import APP_PY, README, FakeLLM, commit, git, section_from_prompt

import docsync.action as action
from docsync.github import GitHub

NEW_APP = APP_PY.replace("timeout=30", "timeout=10")
GITENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


class FakeGitHub:
    """Records REST calls made by docsync.action."""

    def __init__(self):
        self.calls, self.fail_comment, self.comments, self.prs = [], False, {}, []

    def handler(self, req: httpx.Request):
        body = json.loads(req.content) if req.content else None
        self.calls.append((req.method, req.url.path, body))
        p = req.url.path
        if p.endswith("/comments") and req.method == "GET":
            return httpx.Response(200, json=[{"id": k, "body": v} for k, v in self.comments.items()])
        if p.endswith("/comments") and req.method == "POST":
            if self.fail_comment:
                return httpx.Response(403, json={"message": "Resource not accessible by integration"})
            self.comments[len(self.comments) + 1] = body["body"]
            return httpx.Response(201, json={"id": 1})
        if "/issues/comments/" in p:
            self.comments[int(p.rsplit("/", 1)[1])] = body["body"]
            return httpx.Response(200, json={})
        if p.endswith("/pulls") and req.method == "GET":
            return httpx.Response(200, json=[])
        if p.endswith("/pulls") and req.method == "POST":
            self.prs.append(body)
            return httpx.Response(201, json={"number": 99, "html_url": "https://github.com/o/r/pull/99"})
        if p.endswith("/labels"):
            return httpx.Response(200, json=[])
        return httpx.Response(404, json={"message": "nope"})


@pytest.fixture
def scenario(repo, tmp_path, monkeypatch):
    """A repo with a bare `origin`, a PR branch that makes README stale, and a fake GitHub API."""
    root = repo({"app.py": APP_PY, "README.md": README})
    base = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "-b", "feature")
    commit(root, {"app.py": NEW_APP})
    head = git(root, "rev-parse", "HEAD")
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    git(root, "remote", "add", "origin", str(bare))
    git(root, "push", "-q", "origin", "main", "feature")
    fake = FakeGitHub()
    monkeypatch.setattr(action, "GitHub", lambda token, repo, api="https://api.github.com":
                        GitHub(token, repo, api, http=httpx.Client(transport=httpx.MockTransport(fake.handler))))
    llm = FakeLLM(repair=lambda u: {"updated_section": section_from_prompt(u).replace("30 seconds", "10 seconds"),
                                    "confidence": 0.95, "summary": "timeout is now 10s"})
    monkeypatch.setattr(action, "build_llm", lambda cfg, env=None, **kw: llm)
    for k, v in GITENV.items():
        monkeypatch.setenv(k, v)

    def env(pr_extra=None, **extra):
        pr = {"number": 7, "base": {"sha": base, "ref": "main", "repo": {"full_name": "o/r"}},
              "head": {"sha": head, "ref": "feature", "repo": {"full_name": "o/r"}}}
        pr.update(pr_extra or {})
        ev = tmp_path / "event.json"
        ev.write_text(json.dumps({"pull_request": pr}))
        return {"GITHUB_WORKSPACE": str(root), "GITHUB_EVENT_NAME": "pull_request",
                "GITHUB_EVENT_PATH": str(ev), "GITHUB_REPOSITORY": "o/r", "INPUT_GITHUB-TOKEN": "tok",
                "GITHUB_OUTPUT": str(tmp_path / "out.txt"), "GITHUB_STEP_SUMMARY": str(tmp_path / "sum.md"),
                "PATH": os.environ["PATH"], "HOME": str(tmp_path), **GITENV, **extra}

    return root, bare, fake, env, tmp_path


def outputs(tmp_path):
    return dict(l.split("=", 1) for l in (tmp_path / "out.txt").read_text().splitlines())


def test_pr_flow_opens_fix_pr_and_comments(scenario):
    root, bare, fake, env, tmp = scenario
    assert action.run_action(env()) == 0
    # fix branch pushed, stacked on the feature branch, containing only the doc change
    refs = subprocess.run(["git", "branch", "--list", "docsync/pr-7"], cwd=bare, capture_output=True, text=True).stdout
    assert "docsync/pr-7" in refs
    changed = subprocess.run(["git", "diff", "--name-only", "feature", "docsync/pr-7"], cwd=bare,
                             capture_output=True, text=True).stdout.split()
    assert changed == ["README.md"]
    shown = subprocess.run(["git", "show", "docsync/pr-7:README.md"], cwd=bare, capture_output=True, text=True).stdout
    assert "10 seconds" in shown
    pr = fake.prs[0]
    assert pr["head"] == "docsync/pr-7" and pr["base"] == "feature"
    comment = next(iter(fake.comments.values()))
    assert "<!-- docsync-report -->" in comment and "auto-fixed" in comment and "#99" in comment
    assert "blob/" in comment  # links to the stale section
    out = outputs(tmp)
    assert out["stale-sections"] == "1" and out["fix-pr-url"].endswith("/pull/99")
    assert "Doc Check Results" in (tmp / "sum.md").read_text()


def test_rerun_updates_sticky_comment(scenario):
    root, bare, fake, env, tmp = scenario
    action.run_action(env())
    git(root, "checkout", "-q", "feature")
    action.run_action(env())
    assert len(fake.comments) == 1  # updated, not duplicated


def test_dry_run_makes_no_pr(scenario):
    root, bare, fake, env, tmp = scenario
    assert action.run_action(env(**{"INPUT_DRY-RUN": "true"})) == 0
    assert fake.prs == [] and "Dry-run" in next(iter(fake.comments.values()))


def test_fork_pr_never_pushes(scenario):
    root, bare, fake, env, tmp = scenario
    fork = {"head": {"sha": git(root, "rev-parse", "HEAD"), "ref": "feature",
                     "repo": {"full_name": "someone/r"}}}
    assert action.run_action(env(fork)) == 0
    assert fake.prs == []
    assert "fork" in next(iter(fake.comments.values()))


def test_comment_failure_falls_back_to_summary(scenario):
    root, bare, fake, env, tmp = scenario
    fake.fail_comment = True
    assert action.run_action(env(**{"INPUT_DRY-RUN": "true"})) == 0
    assert "Doc Check Results" in (tmp / "sum.md").read_text()


def test_skips_its_own_branches(scenario):
    root, bare, fake, env, tmp = scenario
    own = {"head": {"sha": "x", "ref": "docsync/pr-3", "repo": {"full_name": "o/r"}}}
    assert action.run_action(env(own)) == 0 and fake.calls == []


def test_fail_on_stale(scenario):
    root, bare, fake, env, tmp = scenario
    assert action.run_action(env(**{"INPUT_DRY-RUN": "true", "INPUT_FAIL-ON-STALE": "true"})) == 1


def test_inputs_parsing():
    env = {"INPUT_LLM-API-KEY": "k", "INPUT_AUTO-MERGE": "true", "INPUT_DOCS": "README.md, docs/**/*.md\nextra.md"}
    from docsync.config import Config
    cfg = Config()
    ov = action.apply_inputs(cfg, env)
    assert ov["api_key"] == "k" and cfg.github.auto_merge and cfg.docs == ["README.md", "docs/**/*.md", "extra.md"]
