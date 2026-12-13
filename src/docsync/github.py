"""Minimal GitHub REST client (just what the Action needs)."""

from __future__ import annotations

import httpx

from .report import MARKER


class GitHubError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


class GitHub:
    def __init__(self, token: str, repo: str, api_url: str = "https://api.github.com",
                 http: httpx.Client | None = None):
        self.repo = repo
        self.api = api_url.rstrip("/")
        self.http = http or httpx.Client(timeout=30)
        self.headers = {
            "authorization": f"Bearer {token}",
            "accept": "application/vnd.github+json",
            "x-github-api-version": "2022-11-28",
            "user-agent": "docsync",
        }

    def _req(self, method: str, path: str, **kw):
        resp = self.http.request(method, f"{self.api}/repos/{self.repo}{path}", headers=self.headers, **kw)
        if resp.status_code >= 400:
            try:
                msg = resp.json().get("message", resp.text)
            except ValueError:
                msg = resp.text
            raise GitHubError(resp.status_code, str(msg)[:300])
        return resp.json() if resp.content else None

    # -- comments
    def find_comment(self, number: int, marker: str = MARKER) -> int | None:
        page = 1
        while True:
            items = self._req("GET", f"/issues/{number}/comments", params={"per_page": 100, "page": page})
            for c in items:
                if marker in (c.get("body") or ""):
                    return c["id"]
            if len(items) < 100:
                return None
            page += 1

    def upsert_comment(self, number: int, body: str) -> None:
        existing = self.find_comment(number)
        if existing:
            self._req("PATCH", f"/issues/comments/{existing}", json={"body": body})
        else:
            self._req("POST", f"/issues/{number}/comments", json={"body": body})

    # -- pull requests
    def find_pr(self, head: str, base: str) -> dict | None:
        items = self._req("GET", "/pulls", params={"state": "open", "head": head, "base": base})
        return items[0] if items else None

    def create_pr(self, title: str, body: str, head: str, base: str) -> dict:
        return self._req("POST", "/pulls", json={"title": title, "body": body, "head": head, "base": base})

    def update_pr(self, number: int, title: str, body: str) -> dict:
        return self._req("PATCH", f"/pulls/{number}", json={"title": title, "body": body})

    def add_labels(self, number: int, labels: list[str]) -> None:
        if labels:
            self._req("POST", f"/issues/{number}/labels", json={"labels": labels})

    def merge_pr(self, number: int, method: str = "squash") -> None:
        self._req("PUT", f"/pulls/{number}/merge", json={"merge_method": method})
