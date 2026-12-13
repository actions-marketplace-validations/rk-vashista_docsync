import json

import httpx
import pytest

from docsync.llm import LLMError, complete_json, detect_provider, extract_json, make_llm
from docsync.llm.anthropic import AnthropicLLM
from docsync.llm.base import HTTPLLM


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_extract_json_variants():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('Sure!\n```json\n{"a": 2}\n```\nDone') == {"a": 2}
    assert extract_json('blah {"a": 3} trailing') == {"a": 3}
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_anthropic_request_and_parse():
    seen = {}

    def handler(req):
        seen["url"], seen["headers"], seen["body"] = str(req.url), req.headers, json.loads(req.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "hi"}],
                                         "usage": {"input_tokens": 7, "output_tokens": 3}})

    llm = make_llm("anthropic", env={"ANTHROPIC_API_KEY": "k"}, http=client(handler))
    assert llm.complete("sys", "user", json_mode=True) == "hi"
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "k" and seen["headers"]["anthropic-version"]
    assert seen["body"]["messages"] == [{"role": "user", "content": "user"}]
    assert "JSON" in seen["body"]["system"]
    assert (llm.usage.calls, llm.usage.input_tokens, llm.usage.output_tokens) == (1, 7, 3)


def test_openai_compat_request_shape_and_openrouter_headers():
    seen = []

    def handler(req):
        seen.append((str(req.url), req.headers, json.loads(req.content)))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}}],
                                         "usage": {"prompt_tokens": 4, "completion_tokens": 2}})

    llm = make_llm("openrouter", "anthropic/claude-x", env={"OPENROUTER_API_KEY": "or-key"}, http=client(handler))
    assert complete_json(llm, "s", "u") == {"ok": True}
    url, headers, body = seen[0]
    assert url == "https://openrouter.ai/api/v1/chat/completions"
    assert headers["authorization"] == "Bearer or-key" and headers["x-title"] == "docsync"
    assert body["model"] == "anthropic/claude-x" and body["response_format"] == {"type": "json_object"}
    assert body["max_tokens"] == 4096 and "max_completion_tokens" not in body


def test_openai_uses_max_completion_tokens():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    make_llm("openai", env={"OPENAI_API_KEY": "k"}, http=client(handler)).complete("s", "u")
    assert "max_completion_tokens" in seen and "max_tokens" not in seen


def test_openai_param_fallbacks():
    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if "temperature" in body:
            return httpx.Response(400, json={"error": {"message": "Unsupported value: 'temperature' does not support 0"}})
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "response_format is not supported"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "fine"}}]})

    llm = make_llm("custom", "m", base_url="http://x/v1", env={}, http=client(handler))
    assert llm.complete("s", "u", json_mode=True) == "fine"
    assert "temperature" not in bodies[-1] and "response_format" not in bodies[-1]


def test_retry_on_429_then_success(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    n = {"c": 0}

    def handler(req):
        n["c"] += 1
        if n["c"] < 3:
            return httpx.Response(429, headers={"retry-after": "1"}, json={})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    llm = make_llm("openai", env={"OPENAI_API_KEY": "k"}, http=client(handler))
    assert llm.complete("s", "u") == "ok" and n["c"] == 3


def test_gives_up_after_retries(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    llm = make_llm("openai", env={"OPENAI_API_KEY": "k"}, http=client(lambda r: httpx.Response(503, text="down")))
    with pytest.raises(LLMError):
        llm.complete("s", "u")


def test_http_error_surfaces():
    llm = make_llm("openai", env={"OPENAI_API_KEY": "k"},
                   http=client(lambda r: httpx.Response(401, text='{"error":"bad key"}')))
    with pytest.raises(LLMError, match="401"):
        llm.complete("s", "u")


def test_complete_json_retries_once_on_garbage():
    replies = iter(["not json", '{"fixed": 1}'])

    class L:
        name, model = "x", "y"

        def complete(self, system, user, *, json_mode=False):
            return next(replies)

    assert complete_json(L(), "s", "u") == {"fixed": 1}


def test_detection_order_and_none():
    assert detect_provider({}) is None
    assert detect_provider({"OPENAI_API_KEY": "x"}) == "openai"
    assert detect_provider({"OPENAI_API_KEY": "x", "ANTHROPIC_API_KEY": "y"}) == "anthropic"
    assert detect_provider({"OPENROUTER_API_KEY": "z"}) == "openrouter"
    assert detect_provider({"DOCSYNC_API_KEY": "k", "DOCSYNC_BASE_URL": "http://h"}) == "custom"
    assert make_llm("auto", env={}) is None
    assert make_llm("none", env={"ANTHROPIC_API_KEY": "k"}) is None


def test_factory_errors_and_aliases():
    with pytest.raises(LLMError, match="API key"):
        make_llm("anthropic", env={})
    with pytest.raises(LLMError, match="unknown provider"):
        make_llm("nope", env={})
    with pytest.raises(LLMError, match="needs a model"):
        make_llm("groq", env={"GROQ_API_KEY": "k"})
    with pytest.raises(LLMError, match="base URL"):
        make_llm("custom", "m", env={})
    assert isinstance(make_llm("claude", env={"ANTHROPIC_API_KEY": "k"}), AnthropicLLM)
    local = make_llm("ollama", "llama3", env={})  # no key required
    assert isinstance(local, HTTPLLM) and local.base_url.startswith("http://localhost")


def test_universal_key_env():
    llm = make_llm("openai", env={"DOCSYNC_API_KEY": "universal"})
    assert llm.api_key == "universal"
