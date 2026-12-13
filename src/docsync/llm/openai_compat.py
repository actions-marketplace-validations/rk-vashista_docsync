"""OpenAI-compatible chat completions: OpenAI, OpenRouter, Ollama, Groq, Gemini, vLLM, LM Studio..."""

from __future__ import annotations

from dataclasses import dataclass

from .base import HTTPLLM, LLMError


@dataclass
class OpenAICompatLLM(HTTPLLM):
    name: str = "openai"
    base_url: str = "https://api.openai.com/v1"
    extra_headers: dict | None = None
    require_key: bool = True

    def complete(self, system: str, user: str, *, json_mode: bool = False) -> str:
        if self.require_key and not self.api_key:
            raise LLMError(f"{self.name}: no API key configured")
        headers = {"content-type": "application/json", **(self.extra_headers or {})}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        payload: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self.temperature,
        }
        # OpenAI's newer models want max_completion_tokens; most compatible servers want max_tokens.
        token_key = "max_completion_tokens" if "api.openai.com" in self.base_url else "max_tokens"
        payload[token_key] = self.max_tokens
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        url = self.base_url.rstrip("/") + "/chat/completions"

        # Different servers reject different parameters; strip whatever the server objects to.
        for _ in range(4):
            resp = self._post(url, headers, payload)
            if resp.status_code != 400:
                break
            body = resp.text
            if "response_format" in payload and "response_format" in body:
                payload.pop("response_format")
            elif "temperature" in payload and "temperature" in body:
                payload.pop("temperature")
            elif token_key in payload and ("max_tokens" in body or "max_completion_tokens" in body):
                value = payload.pop(token_key)
                token_key = "max_tokens" if token_key == "max_completion_tokens" else "max_completion_tokens"
                payload[token_key] = value
            else:
                break
        if resp.status_code >= 400:
            raise LLMError(f"{self.name}: HTTP {resp.status_code}: {resp.text[:400]}")
        data = resp.json()
        if "error" in data and not data.get("choices"):
            raise LLMError(f"{self.name}: {data['error']}")
        usage = data.get("usage") or {}
        self.usage.add(usage.get("prompt_tokens"), usage.get("completion_tokens"))
        choice = (data.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content") or ""
        if isinstance(content, list):  # some servers return content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        return content
