"""Thin wrapper around the git CLI."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


class GitError(RuntimeError):
    pass


def run_git(args: list[str], cwd: str | Path, *, check: bool = True, redact: str = "") -> str:
    proc = subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True, errors="replace",
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"},
    )
    if check and proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip()
        cmd = " ".join(args)
        if redact:
            msg, cmd = msg.replace(redact, "***"), cmd.replace(redact, "***")
        raise GitError(f"git {cmd} failed: {msg}")
    return proc.stdout


@dataclass
class FileChange:
    status: str  # A | M | D | R
    old_path: str | None
    new_path: str | None


class Git:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def run(self, *args: str, check: bool = True) -> str:
        return run_git(list(args), self.root, check=check)

    def is_repo(self) -> bool:
        return self.run("rev-parse", "--is-inside-work-tree", check=False).strip() == "true"

    def toplevel(self) -> Path:
        return Path(self.run("rev-parse", "--show-toplevel").strip())

    def rev(self, ref: str) -> str | None:
        out = self.run("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False).strip()
        return out or None

    def merge_base(self, a: str, b: str) -> str | None:
        out = self.run("merge-base", a, b, check=False).strip()
        return out or None

    def default_base(self) -> str:
        """Best guess at the branch a change will merge into."""
        for ref in ("origin/main", "origin/master", "main", "master"):
            if self.rev(ref):
                mb = self.merge_base(ref, "HEAD")
                if mb and mb != self.rev("HEAD"):
                    return mb
                if mb and self.rev("HEAD~1"):
                    return "HEAD~1"
        return "HEAD~1"

    def diff_files(self, base: str, head: str | None) -> list[FileChange]:
        """Changed files between `base` and `head` (None = working tree), with rename detection."""
        args = ["diff", "--name-status", "-M", "-z", base]
        if head:
            args.append(head)
        raw = self.run(*args).split("\0")
        out, i = [], 0
        while i < len(raw) and raw[i]:
            status = raw[i][0]
            if status in "RC":
                out.append(FileChange("R" if status == "R" else "A", raw[i + 1], raw[i + 2]))
                i += 3
            else:
                path = raw[i + 1]
                out.append(FileChange(status, path if status in "MD" else None,
                                      None if status == "D" else path))
                i += 2
        return out

    def show(self, ref: str, path: str) -> str | None:
        proc = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=str(self.root),
                              capture_output=True, errors="replace", text=True)
        return proc.stdout if proc.returncode == 0 else None

    def ls_files(self) -> list[str]:
        out = self.run("ls-files", "-z", "--cached", "--others", "--exclude-standard")
        return [p for p in out.split("\0") if p]
