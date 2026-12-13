from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from docsync.config import Config
from docsync.llm.base import Usage

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                         env={**os.environ, **GIT_ENV})
    return out.stdout.strip()


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


@pytest.fixture
def repo(tmp_path):
    """A git repo factory: repo(files) -> path with one 'base' commit."""
    def make(files: dict[str, str]) -> Path:
        root = tmp_path / "repo"
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        write(root, files)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "base")
        return root
    return make


def commit(root: Path, files: dict[str, str], msg: str = "change") -> None:
    write(root, files)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", msg)


class FakeLLM:
    """Scripted LLM. Routes by system prompt; records every call."""

    name, model = "fake", "fake-1"

    def __init__(self, verify=None, repair=None, validate=None):
        self.usage = Usage()
        self.calls: list[tuple[str, str]] = []
        self.verify = verify or (lambda user: {"stale": True, "confidence": 0.95,
                                               "change_type": "simple", "reason": "changed",
                                               "stale_excerpts": []})
        self.repair = repair
        self.validate = validate or (lambda user: {"accurate": True, "preserved_correct_parts": True,
                                                   "style_consistent": True, "confidence": 0.95, "issues": []})

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str:
        self.usage.add(10, 5)
        self.calls.append((system[:300], user))
        if "documentation auditor" in system:
            return json.dumps(self.verify(user))
        if "technical writer" in system:
            return json.dumps(self.repair(user))
        if "quality gate" in system:
            return json.dumps(self.validate(user))
        raise AssertionError("unexpected prompt")

    def count(self, needle: str) -> int:
        return sum(1 for s, _ in self.calls if needle in s)


@pytest.fixture
def cfg():
    c = Config()
    c.detect.concurrency = 1
    return c


def section_from_prompt(user: str) -> str:
    return user.split("<section>\n", 1)[1].split("\n</section>", 1)[0]


APP_PY = '''"""App."""


def connect(host, timeout=30):
    """Connect to a host."""
    return host, timeout


def helper():
    return 1
'''

README = '''# App

## Usage

Call `connect(host)` to open a connection. It waits 30 seconds by default.

## Other

Nothing about the API here.
'''
