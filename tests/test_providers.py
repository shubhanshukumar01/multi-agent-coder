"""Every provider is exercised against a fake HTTP server (httpx.MockTransport); no network needed."""

import json

import httpx
import pytest

from agentcoder.config import ProviderSettings
from agentcoder.llm import ChatMessage, LLMError, create_provider

HELLO = [ChatMessage("user", "Say hello")]


def provider(type_name, handler, **settings):
    settings.setdefault("api_key", "test-key")
    return create_provider(type_name, ProviderSettings(type=type_name, **settings), transport=httpx.MockTransport(handler))


def sse(*events):
    body = "".join(f"data: {json.dumps(e) if not isinstance(e, str) else e}\n\n" for e in events)
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    async def instant(_seconds):
        return None

    monkeypatch.setattr("agentcoder.llm.base.asyncio.sleep", instant)


# ---------------------------------------------------------------- OpenAI / Grok / compatible
async def test_openai_complete_and_reasoning_params():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "choices": [{"message": {"content": "<think>hmm</think>Hello!"}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
        })

    llm = provider("openai", handler)
    result = await llm.complete(HELLO, model="gpt-5", system="Be brief", temperature=0.2, max_tokens=50, json_mode=True)
    assert result.text == "Hello!" and (result.input_tokens, result.output_tokens) == (5, 2)
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    assert seen["auth"] == "Bearer test-key"
    body = seen["body"]
    assert body["messages"][0] == {"role": "system", "content": "Be brief"}
    assert body["max_completion_tokens"] == 50 and "temperature" not in body  # reasoning model
    assert body["response_format"] == {"type": "json_object"}


async def test_openai_streaming_emits_tokens():
    def handler(request):
        assert json.loads(request.content)["stream"] is True
        return sse(
            {"choices": [{"delta": {"content": "Hel"}}]},
            {"choices": [{"delta": {"content": "lo"}}]},
            {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2}},
            "[DONE]",
        )

    tokens = []
    result = await provider("openai", handler).complete(HELLO, model="gpt-4.1", on_token=tokens.append)
    assert tokens == ["Hel", "lo"] and result.text == "Hello" and result.output_tokens == 2


async def test_unsupported_temperature_is_dropped_and_retried():
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        if "temperature" in bodies[-1]:
            return httpx.Response(400, json={"error": {"message": "Unsupported value: 'temperature'"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    result = await provider("grok", handler).complete(HELLO, model="grok-4", temperature=0.3)
    assert result.text == "ok" and len(bodies) == 2


async def test_retry_on_server_error_then_success():
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "finally"}}]})

    result = await provider("openai_compatible", handler, api_key=None, base_url="http://gw.local/v1").complete(HELLO, model="m")
    assert result.text == "finally" and len(calls) == 3


async def test_auth_error_is_clear_and_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(401, json={"error": {"message": "Incorrect API key"}})

    with pytest.raises(LLMError) as info:
        await provider("openai", handler).complete(HELLO, model="gpt-5")
    assert "HTTP 401" in str(info.value) and "API key" in str(info.value) and len(calls) == 1


async def test_missing_key_fails_before_any_request():
    def handler(request):
        raise AssertionError("should not be called")

    with pytest.raises(LLMError, match="No API key"):
        await provider("anthropic", handler, api_key=None).complete(HELLO, model="claude-sonnet-5-5")


async def test_openai_model_listing_filters_non_chat_models():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "gpt-5"}, {"id": "text-embedding-3-small"}, {"id": "gpt-4o-realtime"}, {"id": "o4-mini"}]})

    models = await provider("openai", handler).list_models()
    assert [m["id"] for m in models] == ["gpt-5", "o4-mini"]


# ---------------------------------------------------------------- Anthropic
async def test_anthropic_complete_and_stream():
    def handler(request):
        assert request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "test-key" and request.headers["anthropic-version"]
        body = json.loads(request.content)
        assert body["system"].startswith("Be brief") and body["messages"][0]["role"] == "user"
        if body.get("stream"):
            return sse(
                {"type": "message_start", "message": {"usage": {"input_tokens": 7}}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi "}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "there"}},
                {"type": "message_delta", "usage": {"output_tokens": 2}},
                {"type": "message_stop"},
            )
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Hi there"}], "usage": {"input_tokens": 7, "output_tokens": 2}})

    llm = provider("anthropic", handler)
    assert (await llm.complete(HELLO, model="claude-sonnet-5-5", system="Be brief")).text == "Hi there"
    tokens = []
    streamed = await llm.complete(HELLO, model="claude-sonnet-5-5", system="Be brief", on_token=tokens.append)
    assert tokens == ["Hi ", "there"] and (streamed.input_tokens, streamed.output_tokens) == (7, 2)


# ---------------------------------------------------------------- Gemini
async def test_gemini_complete_and_stream():
    def handler(request):
        assert request.headers["x-goog-api-key"] == "test-key"
        body = json.loads(request.content)
        assert body["generationConfig"]["responseMimeType"] == "application/json"
        if request.url.path.endswith(":streamGenerateContent"):
            assert request.url.params["alt"] == "sse"
            return sse(
                {"candidates": [{"content": {"parts": [{"text": "{\"a\":"}]}}]},
                {"candidates": [{"content": {"parts": [{"text": " 1}"}]}}], "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 3}},
            )
        assert request.url.path.endswith("/models/gemini-2.5-flash:generateContent")
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}, {"text": "{\"a\": 1}"}]}}],
            "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 3},
        })

    llm = provider("gemini", handler)
    assert (await llm.complete(HELLO, model="gemini-2.5-flash", json_mode=True)).text == "{\"a\": 1}"
    tokens = []
    streamed = await llm.complete(HELLO, model="gemini-2.5-flash", json_mode=True, on_token=tokens.append)
    assert "".join(tokens) == "{\"a\": 1}" and streamed.output_tokens == 3


# ---------------------------------------------------------------- Ollama
def ollama_server(models, pulled=None):
    def handler(request):
        path = request.url.path
        if path == "/api/tags":
            return httpx.Response(200, json={"models": models})
        if path == "/api/pull":
            name = json.loads(request.content)["model"]
            if pulled is not None:
                pulled.append(name)
            lines = [
                {"status": "pulling manifest"},
                {"status": "pulling abc123", "total": 100, "completed": 40},
                {"status": "pulling abc123", "total": 100, "completed": 100},
                {"status": "success"},
            ]
            return httpx.Response(200, content="\n".join(json.dumps(line) for line in lines).encode())
        if path == "/api/chat":
            body = json.loads(request.content)
            if "think" in body:
                return httpx.Response(400, json={"error": f"\"{body['model']}\" does not support thinking"})
            if body["stream"]:
                chunks = [{"message": {"content": "Hel"}}, {"message": {"content": "lo"}}, {"done": True, "prompt_eval_count": 9, "eval_count": 2}]
                return httpx.Response(200, content="\n".join(json.dumps(c) for c in chunks).encode())
            return httpx.Response(200, json={"message": {"content": "Hello"}, "prompt_eval_count": 9, "eval_count": 2})
        return httpx.Response(404)

    return handler


TAGS = [
    {"name": "qwen3:8b", "size": 5_200_000_000, "details": {"parameter_size": "8.2B", "quantization_level": "Q4_K_M", "family": "qwen3"}},
    {"name": "nomic-embed-text:latest", "size": 274_000_000, "details": {"family": "nomic-bert"}},
    {"name": "llama3.2:latest", "capabilities": ["completion", "tools"], "details": {}},
]


async def test_ollama_lists_models_and_flags_embeddings():
    llm = provider("ollama", ollama_server(TAGS), api_key=None)
    models = await llm.list_models()
    assert [(m["id"], m["chat"]) for m in models] == [("llama3.2:latest", True), ("qwen3:8b", True), ("nomic-embed-text:latest", False)]
    assert models[1]["parameter_size"] == "8.2B"
    assert await llm.is_installed("llama3.2") and not await llm.is_installed("mistral")


async def test_ollama_chat_retries_without_think_flag_and_streams():
    llm = provider("ollama", ollama_server(TAGS), api_key=None, options={"think": False, "num_ctx": 8192})
    assert (await llm.complete(HELLO, model="qwen3:8b")).text == "Hello"
    tokens = []
    result = await llm.complete(HELLO, model="qwen3:8b", on_token=tokens.append)
    assert tokens == ["Hel", "lo"] and (result.input_tokens, result.output_tokens) == (9, 2)


async def test_ollama_pull_streams_progress():
    pulled = []
    llm = provider("ollama", ollama_server(TAGS, pulled), api_key=None)
    events = [event async for event in llm.pull("qwen2.5-coder:7b")]
    assert pulled == ["qwen2.5-coder:7b"]
    assert events[-1] == {"status": "success"} and events[1]["completed"] == 40


async def test_ollama_unreachable_gives_a_helpful_error():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    llm = provider("ollama", handler, api_key=None)
    with pytest.raises(LLMError, match="Is it running"):
        await llm.list_models()
    assert [e async for e in llm.pull("qwen3:8b")][0]["error"].startswith("Cannot reach Ollama")


def test_ollama_base_url_normalization(monkeypatch):
    def llm(url):
        return create_provider("ollama", ProviderSettings(type="ollama", base_url=url))

    assert llm("0.0.0.0").base_url == "http://127.0.0.1:11434"
    assert llm("http://gpu-box:11434/").base_url == "http://gpu-box:11434"
    monkeypatch.setenv("OLLAMA_HOST", "remote:1234")
    assert llm(None).base_url == "http://remote:1234"


# ---------------------------------------------------------------- Demo provider
async def test_mock_provider_streams_a_plan():
    llm = create_provider("mock", ProviderSettings(type="mock", options={"delay": 0}))
    tokens = []
    result = await llm.complete([ChatMessage("user", "PROJECT: Demo\nPACKAGE: demo\nUI: none")], model="demo",
                                purpose="supervisor.plan", on_token=tokens.append)
    assert "".join(tokens) == result.text and "\"tasks\"" in result.text
