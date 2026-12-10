"""Anthropic Messages API."""

from __future__ import annotations

import json
from typing import Any

from .base import ChatMessage, LLMError, LLMProvider, LLMResponse, TokenCallback, iter_sse, raise_for_status

JSON_INSTRUCTION = "\n\nRespond with a single valid JSON object and nothing else."


class AnthropicProvider(LLMProvider):
    type_name = "anthropic"
    env_key_hint = "ANTHROPIC_API_KEY"
    api_version = "2023-06-01"

    def headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key(),
            "anthropic-version": self.api_version,
            "content-type": "application/json",
        }

    @staticmethod
    def _messages(messages: list[ChatMessage]) -> list[dict[str, str]]:
        merged: list[dict[str, str]] = []
        for message in messages:
            role = "assistant" if message.role == "assistant" else "user"
            if merged and merged[-1]["role"] == role:
                merged[-1]["content"] += "\n\n" + message.content
            else:
                merged.append({"role": role, "content": message.content})
        if not merged or merged[0]["role"] != "user":
            merged.insert(0, {"role": "user", "content": "Continue."})
        return merged

    async def _complete(self, messages, *, model, system, temperature, max_tokens, json_mode, on_token, purpose):
        try:
            return await self._request(messages, model, system, temperature, max_tokens, json_mode, on_token)
        except LLMError as exc:
            if exc.status == 400 and temperature is not None and "temperature" in str(exc).lower():
                return await self._request(messages, model, system, None, max_tokens, json_mode, on_token)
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
        body: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": self._messages(messages)}
        system_text = (system or "") + (JSON_INSTRUCTION if json_mode else "")
        if system_text.strip():
            body["system"] = system_text.strip()
        if temperature is not None:
            body["temperature"] = temperature
        url = f"{self.base_url}/v1/messages"

        async with self.client() as client:
            if on_token is None:
                response = await client.post(url, json=body, headers=self.headers())
                await raise_for_status(response, self.label)
                data = response.json()
                text = "".join(block.get("text", "") for block in data.get("content", []) if block.get("type") == "text")
                usage = data.get("usage") or {}
                return LLMResponse(text, model, usage.get("input_tokens") or 0, usage.get("output_tokens") or 0)

            body["stream"] = True
            parts: list[str] = []
            input_tokens = output_tokens = 0
            async with client.stream("POST", url, json=body, headers=self.headers()) as response:
                await raise_for_status(response, self.label)
                async for event, data in iter_sse(response):
                    try:
                        payload = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    kind = payload.get("type") or event
                    if kind == "message_start":
                        input_tokens = ((payload.get("message") or {}).get("usage") or {}).get("input_tokens") or 0
                    elif kind == "content_block_delta":
                        delta = payload.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            parts.append(delta["text"])
                            on_token(delta["text"])
                    elif kind == "message_delta":
                        output_tokens = (payload.get("usage") or {}).get("output_tokens") or output_tokens
                    elif kind == "error":
                        error = payload.get("error") or {}
                        raise LLMError(
                            f"{self.label}: {error.get('message', 'stream error')}",
                            retryable=error.get("type") in {"overloaded_error", "api_error"},
                        )
            return LLMResponse("".join(parts), model, input_tokens, output_tokens)

    async def list_models(self) -> list[dict[str, Any]]:
        async with self.client(timeout=30) as client:
            response = await client.get(f"{self.base_url}/v1/models", params={"limit": 100}, headers=self.headers())
            await raise_for_status(response, self.label)
            data = response.json()
        return [{"id": item["id"], "name": item.get("display_name", "")} for item in data.get("data", []) if item.get("id")]
