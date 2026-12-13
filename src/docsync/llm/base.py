"""Provider-agnostic LLM interface."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Protocol

import httpx


class LLMError(RuntimeError):
    pass


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, i: int | None, o: int | None) -> None:
        self.calls += 1
        self.input_tokens += i or 0
        self.output_tokens += o or 0


class LLM(Protocol):
    """Anything with this shape can drive docsync (providers, test doubles)."""

    name: str
    model: str
    usage: Usage

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str: ...


@dataclass
class HTTPLLM:
    """Shared plumbing: retries with backoff, usage accounting."""

    model: str
    api_key: str = ""
    base_url: str = ""
    temperature: float = 0.0
    max_tokens: int = 4096
    timeout: float = 120.0
    http: httpx.Client | None = None
    name: str = "http"
    usage: Usage = field(default_factory=Usage)
    max_retries: int = 4

    def _client(self) -> httpx.Client:
        if self.http is None:
            self.http = httpx.Client(timeout=self.timeout)
        return self.http

    def _post(self, url: str, headers: dict, payload: dict) -> httpx.Response:
        delay = 2.0
        last: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                resp = self._client().post(url, headers=headers, json=payload)
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                last = exc
            else:
                if resp.status_code not in (408, 409, 429, 500, 502, 503, 504, 529):
                    return resp
                last = LLMError(f"{self.name}: HTTP {resp.status_code}: {resp.text[:300]}")
                ra = resp.headers.get("retry-after")
                if ra and ra.replace(".", "", 1).isdigit():
                    delay = min(float(ra), 60.0)
            if attempt < self.max_retries - 1:
                time.sleep(delay)
                delay = min(delay * 2, 30.0)
        raise LLMError(f"{self.name}: request failed after {self.max_retries} attempts: {last}")


def extract_json(text: str) -> dict:
    """Pull a JSON object out of a model reply (tolerates code fences and chatter)."""
    text = text.strip()
    candidates = [text]
    for m in re.finditer(r"```(?:json)?\s*(.*?)```", text, re.S):
        candidates.append(m.group(1).strip())
    lo, hi = text.find("{"), text.rfind("}")
    if lo >= 0 < hi:
        candidates.append(text[lo : hi + 1])
    for c in candidates:
        try:
            value = json.loads(c)
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("no JSON object found in model reply")


def complete_json(llm: LLM, system: str, user: str, *, retries: int = 1) -> dict:
    """Ask for JSON; on a malformed reply, retry once with a nudge."""
    prompt = user
    last: Exception | None = None
    for _ in range(retries + 1):
        reply = llm.complete(system, prompt, json_mode=True)
        try:
            return extract_json(reply)
        except ValueError as exc:
            last = exc
            prompt = user + "\n\nYour previous reply was not valid JSON. Reply with ONLY one JSON object."
    raise LLMError(f"model did not return valid JSON: {last}")
