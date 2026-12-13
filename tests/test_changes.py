from conftest import APP_PY, commit

from docsync.changes import compute_changes


def kinds(root, cfg, base="HEAD~1", head="HEAD"):
    cs = compute_changes(root, cfg, base, head)
    return sorted((c.kind, c.probe.qualname) for c in cs.changes), cs


def test_signature_and_behavior_and_noise(repo, cfg):
    root = repo({"app.py": APP_PY})
    commit(root, {"app.py": APP_PY.replace("timeout=30", "timeout=10").replace("return 1", "return 2")})
    got, _ = kinds(root, cfg)
    assert got == [("behavior", "helper"), ("signature", "connect")]


def test_comment_whitespace_docstring_ignored(repo, cfg):
    root = repo({"app.py": APP_PY})
    commit(root, {"app.py": APP_PY.replace('"""Connect to a host."""', '"""New doc."""\n    # note')
                  .replace("return host, timeout", "return  host,  timeout")})
    got, cs = kinds(root, cfg)
    assert got == [] and cs.ignored >= 1


def test_rename_detected(repo, cfg):
    root = repo({"app.py": APP_PY})
    commit(root, {"app.py": APP_PY.replace("def connect(", "def open_conn(")})
    got, cs = kinds(root, cfg)
    assert got == [("renamed", "connect")]
    assert "renamed to `open_conn`" in cs.changes[0].label()


def test_removed_and_added(repo, cfg):
    root = repo({"app.py": APP_PY})
    commit(root, {"app.py": APP_PY.replace("def helper():\n    return 1\n", "def other():\n    return 'x'\n")})
    got, _ = kinds(root, cfg)
    assert got == [("added", "other"), ("removed", "helper")]


def test_move_between_files_is_not_a_change(repo, cfg):
    root = repo({"a.py": "def f():\n    return 1\n", "b.py": "X = 1\n"})
    commit(root, {"a.py": "", "b.py": "X = 1\n\n\ndef f():\n    return 1\n"})
    got, _ = kinds(root, cfg)
    assert got == []


def test_file_rename_with_edit(repo, cfg):
    root = repo({"old.py": APP_PY})
    (root / "old.py").rename(root / "new.py")
    commit(root, {"new.py": APP_PY.replace("timeout=30", "timeout=5")})
    got, _ = kinds(root, cfg)
    assert got == [("signature", "connect")]


def test_tests_and_ignored_paths_skipped(repo, cfg):
    root = repo({"app.py": APP_PY, "tests/test_app.py": "def test_a():\n    assert 1\n"})
    commit(root, {"tests/test_app.py": "def test_a():\n    assert 2\n", "node_modules/x.py": "def z(): pass\n"})
    got, cs = kinds(root, cfg)
    assert got == [] and cs.code_files_changed == 0


def test_worktree_mode_sees_uncommitted(repo, cfg):
    root = repo({"app.py": APP_PY})
    (root / "app.py").write_text(APP_PY.replace("timeout=30", "timeout=1"))
    cs = compute_changes(root, cfg, "HEAD", None)
    assert [(c.kind, c.probe.qualname) for c in cs.changes] == [("signature", "connect")]
