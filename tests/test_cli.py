import json

import pytest
from conftest import APP_PY, README, FakeLLM, commit, section_from_prompt

import docsync.cli as cli

NEW_APP = APP_PY.replace("timeout=30", "timeout=10")


@pytest.fixture
def project(repo, monkeypatch):
    root = repo({"app.py": APP_PY, "README.md": README})
    commit(root, {"app.py": NEW_APP})
    llm = FakeLLM(repair=lambda u: {"updated_section": section_from_prompt(u).replace("30 seconds", "10 seconds"),
                                    "confidence": 0.95, "summary": "timeout now 10s"})
    monkeypatch.setattr(cli, "build_llm", lambda cfg, **kw: None if kw.get("no_llm") else llm)
    return root


def run(*argv):
    return cli.main(list(argv))


def test_check_text_output(project, capsys):
    assert run("check", "--root", str(project), "--base", "HEAD~1", "-q") == 0
    out = capsys.readouterr().out
    assert "STALE" in out and "README.md" in out and "auto-fix" in out and "10 seconds" in out


def test_check_json_and_exit_code(project, capsys):
    rc = run("check", "--root", str(project), "--base", "HEAD~1", "--format", "json", "--fail-on-stale", "-q")
    data = json.loads(capsys.readouterr().out)
    assert rc == 1 and data["counts"]["stale"] == 1 and data["fixes"][0]["mode"] == "auto"


def test_fix_writes_files_and_clears_fail(project, capsys):
    rc = run("check", "--root", str(project), "--base", "HEAD~1", "--fix", "--fail-on-stale", "-q")
    assert rc == 0 and "10 seconds" in (project / "README.md").read_text()


def test_markdown_output_file(project, tmp_path):
    out = tmp_path / "r.md"
    run("check", "--root", str(project), "--base", "HEAD~1", "--format", "markdown", "-o", str(out), "-q")
    text = out.read_text()
    assert "<!-- docsync-report -->" in text and "Doc Check Results" in text


def test_no_llm_flag(project, capsys):
    assert run("check", "--root", str(project), "--base", "HEAD~1", "--no-llm", "-q") == 0
    assert "SUSPECT" in capsys.readouterr().out


def test_worktree_mode(repo, monkeypatch, capsys):
    root = repo({"app.py": APP_PY, "README.md": README})
    (root / "app.py").write_text(NEW_APP)
    monkeypatch.setattr(cli, "build_llm", lambda cfg, **kw: None)
    assert run("check", "--root", str(root), "--base", "HEAD", "--worktree", "-q") == 0
    assert "SUSPECT" in capsys.readouterr().out


def test_not_a_repo(tmp_path, capsys):
    assert run("check", "--root", str(tmp_path)) == 2
    assert "not a git repository" in capsys.readouterr().err


def test_index_and_links(project, capsys):
    assert run("index", "--root", str(project)) == 0
    graph = json.loads((project / ".docsync" / "graph.json").read_text())
    assert any(l["chunk_id"].endswith("::connect") for l in graph["links"])
    capsys.readouterr()
    assert run("links", "--root", str(project), "connect") == 0
    assert "App > Usage" in capsys.readouterr().out
    assert run("links", "--root", str(project), "zzz-nothing") == 1


def test_init_writes_files_once(tmp_path, capsys):
    assert run("init", "--root", str(tmp_path)) == 0
    assert (tmp_path / ".docsync.toml").is_file()
    assert "uses: rk-vashista/docsync@main" in (tmp_path / ".github/workflows/docsync.yml").read_text()
    run("init", "--root", str(tmp_path), "--force", "--action", "me/docsync@v1")
    assert "uses: me/docsync@v1" in (tmp_path / ".github/workflows/docsync.yml").read_text()
    capsys.readouterr()
    run("init", "--root", str(tmp_path))
    assert "skip" in capsys.readouterr().out


def test_init_templates_are_valid():
    import tomllib
    cfg = tomllib.loads(cli.CONFIG_TEMPLATE)
    assert cfg["docsync"]["llm"]["provider"] == "auto"
    import re
    assert "uses: {action}" in cli.WORKFLOW_TEMPLATE and re.search(r"fetch-depth: 0", cli.WORKFLOW_TEMPLATE)


def test_providers_lists_all(capsys):
    assert run("providers") == 0
    out = capsys.readouterr().out
    for name in ("anthropic", "openai", "openrouter", "ollama", "custom"):
        assert name in out


def test_config_file_and_env_override(repo, monkeypatch):
    from docsync.config import load_config
    root = repo({"README.md": "# x\n"})
    (root / ".docsync.toml").write_text('[docsync]\ndocs = ["README.md"]\n[docsync.llm]\nprovider = "openai"\nmodel = "m1"\n'
                                       '[docsync.repair]\nconfidence_threshold = 0.5\n')
    cfg = load_config(root)
    assert cfg.docs == ["README.md"] and cfg.llm.provider == "openai" and cfg.repair.confidence_threshold == 0.5
    monkeypatch.setenv("DOCSYNC_MODEL", "from-env")
    assert load_config(root).llm.model == "from-env"
    (root / ".docsync.toml").unlink()
    (root / "pyproject.toml").write_text('[tool.docsync.llm]\nprovider = "anthropic"\n')
    assert load_config(root).llm.provider == "anthropic"


def test_glob_matching():
    from docsync.config import glob_match
    assert glob_match("src/a/b.py", ["**/*.py"]) and glob_match("b.py", ["**/*.py"])
    assert glob_match("tests/test_x.py", ["tests/**"]) and not glob_match("src/x.py", ["tests/**"])
    assert glob_match("docs/a/b.md", ["docs/**/*.md"]) and not glob_match("a.txt", ["**/*.md"])
    assert glob_match("./README.md", ["README.md"])
