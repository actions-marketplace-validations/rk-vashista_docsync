"""Anthropic Messages API (native)."""

from __future__ import annotations

from dataclasses import dataclass

from .base import HTTPLLM, LLMError


@dataclass
class AnthropicLLM(HTTPLLM):
    name: str = "anthropic"
    base_url: str = "https://api.anthropic.com"

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str:
        if not self.api_key:
            raise LLMError("anthropic: no API key (set ANTHROPIC_API_KEY)")
        if json_mode:
            system += "\n\nRespond with a single JSON object and nothing else."
        payload = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        url = self.base_url.rstrip("/") + "/v1/messages"
        resp = self._post(url, headers, payload)
        if resp.status_code == 400 and "temperature" in resp.text:
            payload.pop("temperature", None)  # some newer models reject explicit temperature
            resp = self._post(url, headers, payload)
        if resp.status_code >= 400:
            raise LLMError(f"anthropic: HTTP {resp.status_code}: {resp.text[:400]}")
        data = resp.json()
        usage = data.get("usage") or {}
        self.usage.add(usage.get("input_tokens"), usage.get("output_tokens"))
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
