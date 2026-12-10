"""Ollama: local models. Also lists installed models and pulls (installs) new ones."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .base import LLMError, LLMProvider, LLMResponse, raise_for_status

EMBEDDING_FAMILIES = {"bert", "nomic-bert", "xlm-roberta"}


def normalize_model_name(name: str) -> str:
    name = name.strip()
    return name if ":" in name.split("/")[-1] else f"{name}:latest"


class OllamaProvider(LLMProvider):
    type_name = "ollama"
    needs_api_key = False

    @property
    def base_url(self) -> str:
        url = (self.settings.base_url or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").strip().rstrip("/")
        if "://" not in url:
            url = "http://" + url
        url = url.replace("://0.0.0.0", "://127.0.0.1")
        host = url.split("://", 1)[1]
        if ":" not in host.split("/")[0]:
            url += ":11434"
        return url

    def connection_error(self, exc: Exception) -> str:
        return f"Cannot reach Ollama at {self.base_url}. Is it running? Start it with 'ollama serve'."

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.settings.api_key:  # e.g. Ollama behind an authenticating proxy
            headers["Authorization"] = f"Bearer {self.settings.api_key}"
        return headers

    async def _complete(self, messages, *, model, system, temperature, max_tokens, json_mode, on_token, purpose):
        options = dict(self.settings.options)
        think = options.pop("think", None)
        keep_alive = options.pop("keep_alive", None)
        options.pop("delay", None)
        if temperature is not None:
            options["temperature"] = temperature
        options["num_predict"] = max_tokens
        chat = [{"role": "system", "content": system}] if system else []
        chat += [{"role": m.role, "content": m.content} for m in messages]
        body: dict[str, Any] = {"model": model, "messages": chat, "stream": on_token is not None, "options": options}
        if json_mode:
            body["format"] = "json"
        if think is not None:
            body["think"] = think
        if keep_alive is not None:
            body["keep_alive"] = keep_alive
        try:
            return await self._chat(body, model, on_token)
        except LLMError as exc:
            if "think" in body and "think" in str(exc).lower():
                body.pop("think")  # model or server doesn't support the flag
                return await self._chat(body, model, on_token)
            if exc.status == 404:
                raise LLMError(
                    f"Model '{model}' is not installed in Ollama. Install it from Settings or run 'ollama pull {model}'.",
                    status=404,
                ) from exc
            raise

    async def _chat(self, body: dict[str, Any], model: str, on_token) -> LLMResponse:
        url = f"{self.base_url}/api/chat"
        async with self.client() as client:
            if on_token is None:
                response = await client.post(url, json=body, headers=self.headers())
                await raise_for_status(response, "Ollama")
                data = response.json()
                if data.get("error"):
                    raise LLMError(f"Ollama: {data['error']}")
                return LLMResponse(
                    (data.get("message") or {}).get("content") or "",
                    model,
                    data.get("prompt_eval_count") or 0,
                    data.get("eval_count") or 0,
                )
            parts: list[str] = []
            input_tokens = output_tokens = 0
            async with client.stream("POST", url, json=body, headers=self.headers()) as response:
                await raise_for_status(response, "Ollama")
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        chunk = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        raise LLMError(f"Ollama: {chunk['error']}")
                    delta = (chunk.get("message") or {}).get("content") or ""
                    if delta:
                        parts.append(delta)
                        on_token(delta)
                    if chunk.get("done"):
                        input_tokens = chunk.get("prompt_eval_count") or 0
                        output_tokens = chunk.get("eval_count") or 0
            return LLMResponse("".join(parts), model, input_tokens, output_tokens)

    # ------------------------------------------------------------------ model management
    async def list_models(self) -> list[dict[str, Any]]:
        try:
            async with self.client(timeout=10) as client:
                response = await client.get(f"{self.base_url}/api/tags", headers=self.headers())
                await raise_for_status(response, "Ollama")
                data = response.json()
        except httpx.TransportError as exc:
            raise LLMError(self.connection_error(exc), retryable=True) from exc
        models = []
        for item in data.get("models", []):
            details = item.get("details") or {}
            capabilities = item.get("capabilities") or []
            name = item.get("name") or item.get("model") or ""
            if capabilities:
                is_embedding = "embedding" in capabilities and "completion" not in capabilities
            else:
                is_embedding = "embed" in name or details.get("family") in EMBEDDING_FAMILIES
            models.append({
                "id": name,
                "size": item.get("size") or 0,
                "parameter_size": details.get("parameter_size", ""),
                "quantization": details.get("quantization_level", ""),
                "family": details.get("family", ""),
                "modified_at": item.get("modified_at", ""),
                "capabilities": capabilities,
                "chat": not is_embedding,
            })
        return sorted(models, key=lambda m: (not m["chat"], m["id"]))

    async def is_installed(self, model: str) -> bool:
        wanted = normalize_model_name(model)
        return any(normalize_model_name(m["id"]) == wanted for m in await self.list_models())

    async def pull(self, model: str) -> AsyncIterator[dict[str, Any]]:
        """Install a model, yielding Ollama's progress objects ({status, total, completed})."""
        timeout = httpx.Timeout(None, connect=15.0)
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as client:
                async with client.stream(
                    "POST", f"{self.base_url}/api/pull", json={"model": model, "name": model, "stream": True},
                    headers=self.headers(),
                ) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", errors="replace")
                        yield {"error": f"Ollama returned HTTP {response.status_code}: {body[:300]}"}
                        return
                    async for line in response.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            yield json.loads(line)
                        except json.JSONDecodeError:
                            continue
        except httpx.TransportError as exc:
            yield {"error": self.connection_error(exc)}
