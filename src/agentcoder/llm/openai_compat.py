"""OpenAI Chat Completions API and everything compatible with it (xAI Grok, gateways)."""

from __future__ import annotations

import json
from typing import Any

from .base import ChatMessage, LLMError, LLMProvider, LLMResponse, TokenCallback, iter_sse, raise_for_status


class OpenAICompatibleProvider(LLMProvider):
    """Generic OpenAI-compatible endpoint: LiteLLM, vLLM, LM Studio, company gateways."""

    type_name = "openai_compatible"
    needs_api_key = False
    max_tokens_param = "max_tokens"
    include_stream_usage = False

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = self.api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def supports_temperature(self, model: str) -> bool:
        return True

    def build_body(
        self,
        messages: list[ChatMessage],
        model: str,
        system: str | None,
        temperature: float | None,
        max_tokens: int,
        json_mode: bool,
        stream: bool,
    ) -> dict[str, Any]:
        chat = [{"role": "system", "content": system}] if system else []
        chat += [{"role": m.role, "content": m.content} for m in messages]
        body: dict[str, Any] = {"model": model, "messages": chat, self.max_tokens_param: max_tokens}
        if temperature is not None and self.supports_temperature(model):
            body["temperature"] = temperature
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if stream:
            body["stream"] = True
            if self.include_stream_usage:
                body["stream_options"] = {"include_usage": True}
        return body

    async def _complete(self, messages, *, model, system, temperature, max_tokens, json_mode, on_token, purpose):
        try:
            return await self._request(messages, model, system, temperature, max_tokens, json_mode, on_token)
        except LLMError as exc:
            text = str(exc).lower()
            if exc.status == 400 and temperature is not None and "temperature" in text:
                return await self._request(messages, model, system, None, max_tokens, json_mode, on_token)
            if exc.status == 400 and json_mode and "response_format" in text:
                return await self._request(messages, model, system, temperature, max_tokens, False, on_token)
            raise

    async def _request(
        self,
        messages: list[ChatMessage],
        model: str,
        system: str | None,
        temperature: float | None,
        max_tokens: int,
        json_mode: bool,
        on_token: TokenCallback | None,
    ) -> LLMResponse:
        url = f"{self.base_url}/chat/completions"
        body = self.build_body(messages, model, system, temperature, max_tokens, json_mode, on_token is not None)
        async with self.client() as client:
            if on_token is None:
                response = await client.post(url, json=body, headers=self.headers())
                await raise_for_status(response, self.label)
                data = response.json()
                choices = data.get("choices") or [{}]
                text = (choices[0].get("message") or {}).get("content") or ""
                usage = data.get("usage") or {}
                return LLMResponse(text, model, usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0)

            parts: list[str] = []
            usage: dict[str, Any] = {}
            async with client.stream("POST", url, json=body, headers=self.headers()) as response:
                await raise_for_status(response, self.label)
                async for _event, data in iter_sse(response):
                    if data.strip() == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        raise LLMError(f"{self.label}: {chunk['error']}")
                    if chunk.get("usage"):
                        usage = chunk["usage"]
                    for choice in chunk.get("choices") or []:
                        delta = (choice.get("delta") or {}).get("content")
                        if delta:
                            parts.append(delta)
                            on_token(delta)
            return LLMResponse("".join(parts), model, usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0)

    async def list_models(self) -> list[dict[str, Any]]:
        async with self.client(timeout=30) as client:
            response = await client.get(f"{self.base_url}/models", headers=self.headers())
            await raise_for_status(response, self.label)
            data = response.json()
        ids = sorted({str(item.get("id")) for item in data.get("data", []) if item.get("id")})
        return [{"id": model_id} for model_id in ids] or await super().list_models()


class OpenAIProvider(OpenAICompatibleProvider):
    type_name = "openai"
    needs_api_key = True
    env_key_hint = "OPENAI_API_KEY"
    max_tokens_param = "max_completion_tokens"
    include_stream_usage = True

    def supports_temperature(self, model: str) -> bool:
        # Reasoning models only accept the default temperature.
        return not model.startswith(("o1", "o3", "o4", "gpt-5"))

    async def list_models(self) -> list[dict[str, Any]]:
        models = await super().list_models()
        chat_prefixes = ("gpt-", "o1", "o3", "o4", "chatgpt")
        skip = ("audio", "realtime", "tts", "transcribe", "image", "search", "embedding")
        filtered = [m for m in models if m["id"].startswith(chat_prefixes) and not any(s in m["id"] for s in skip)]
        return filtered or models


class GrokProvider(OpenAICompatibleProvider):
    type_name = "grok"
    needs_api_key = True
    env_key_hint = "XAI_API_KEY"
