"""Google Gemini API (generativelanguage.googleapis.com)."""

from __future__ import annotations

import json
from typing import Any

from .base import LLMError, LLMProvider, LLMResponse, TokenCallback, iter_sse, raise_for_status


class GeminiProvider(LLMProvider):
    type_name = "gemini"
    env_key_hint = "GEMINI_API_KEY"

    def headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.api_key(), "Content-Type": "application/json"}

    @staticmethod
    def _model_path(model: str) -> str:
        return model if model.startswith(("models/", "tunedModels/")) else f"models/{model}"

    @staticmethod
    def _text(payload: dict[str, Any]) -> str:
        candidates = payload.get("candidates") or []
        if not candidates:
            return ""
        parts = (candidates[0].get("content") or {}).get("parts") or []
        return "".join(part.get("text", "") for part in parts if "text" in part and not part.get("thought"))

    @staticmethod
    def _check_blocked(payload: dict[str, Any]) -> None:
        feedback = payload.get("promptFeedback") or {}
        if feedback.get("blockReason") and not payload.get("candidates"):
            raise LLMError(f"Gemini blocked the prompt: {feedback['blockReason']}")

    async def _complete(self, messages, *, model, system, temperature, max_tokens, json_mode, on_token, purpose):
        body: dict[str, Any] = {
            "contents": [
                {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
                for m in messages
            ],
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if temperature is not None:
            body["generationConfig"]["temperature"] = temperature
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        return await self._request(body, model, on_token)

    async def _request(self, body: dict[str, Any], model: str, on_token: TokenCallback | None) -> LLMResponse:
        path = self._model_path(model)
        async with self.client() as client:
            if on_token is None:
                response = await client.post(f"{self.base_url}/{path}:generateContent", json=body, headers=self.headers())
                await raise_for_status(response, self.label)
                payload = response.json()
                self._check_blocked(payload)
                usage = payload.get("usageMetadata") or {}
                return LLMResponse(
                    self._text(payload), model, usage.get("promptTokenCount") or 0, usage.get("candidatesTokenCount") or 0
                )

            parts: list[str] = []
            usage: dict[str, Any] = {}
            url = f"{self.base_url}/{path}:streamGenerateContent"
            async with client.stream("POST", url, params={"alt": "sse"}, json=body, headers=self.headers()) as response:
                await raise_for_status(response, self.label)
                async for _event, data in iter_sse(response):
                    try:
                        payload = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if payload.get("error"):
                        raise LLMError(f"{self.label}: {payload['error'].get('message', payload['error'])}")
                    self._check_blocked(payload)
                    usage = payload.get("usageMetadata") or usage
                    delta = self._text(payload)
                    if delta:
                        parts.append(delta)
                        on_token(delta)
            return LLMResponse(
                "".join(parts), model, usage.get("promptTokenCount") or 0, usage.get("candidatesTokenCount") or 0
            )

    async def list_models(self) -> list[dict[str, Any]]:
        async with self.client(timeout=30) as client:
            response = await client.get(f"{self.base_url}/models", params={"pageSize": 200}, headers=self.headers())
            await raise_for_status(response, self.label)
            data = response.json()
        models = []
        for item in data.get("models", []):
            if "generateContent" not in (item.get("supportedGenerationMethods") or []):
                continue
            models.append({"id": item["name"].removeprefix("models/"), "name": item.get("displayName", "")})
        return sorted(models, key=lambda m: m["id"])
