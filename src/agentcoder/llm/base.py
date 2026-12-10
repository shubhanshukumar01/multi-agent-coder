"""Provider-neutral LLM interface.

Every provider implements :meth:`LLMProvider._complete` with plain ``httpx`` calls (no vendor
SDKs), optionally streaming tokens through ``on_token`` so the UI can show agents typing live.
"""

from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx

from ..config import DEFAULT_BASE_URLS, ProviderSettings
from ..jsonutil import strip_thinking

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}
TokenCallback = Callable[[str], None]


@dataclass
class ChatMessage:
    role: str  # "user" | "assistant"
    content: str


@dataclass
class LLMResponse:
    text: str
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0


class LLMError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


def _error_text(body: bytes) -> str:
    text = body.decode("utf-8", errors="replace")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return text.strip()[:500] or "no details"
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict):
        error = data.get("error", data)
        if isinstance(error, dict):
            return str(error.get("message") or error.get("status") or error)[:500]
        if isinstance(error, str):
            return error[:500]
        if "message" in data:
            return str(data["message"])[:500]
    return text[:500]


async def raise_for_status(response: httpx.Response, provider: str) -> None:
    if response.status_code < 400:
        return
    try:
        body = await response.aread()
    except Exception:  # pragma: no cover - defensive
        body = b""
    status = response.status_code
    hint = ""
    if status == 401:
        hint = " Check the API key in Settings."
    elif status == 404:
        hint = " Check the model name and base URL."
    raise LLMError(
        f"{provider} returned HTTP {status}: {_error_text(body)}{hint}",
        status=status,
        retryable=status in RETRYABLE_STATUS,
    )


async def iter_sse(response: httpx.Response) -> AsyncIterator[tuple[str, str]]:
    """Yield ``(event, data)`` pairs from a Server-Sent Events stream."""
    event, data_lines = "", []
    async for line in response.aiter_lines():
        if line == "":
            if data_lines:
                yield event or "message", "\n".join(data_lines)
            event, data_lines = "", []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event = value
        elif field == "data":
            data_lines.append(value)
    if data_lines:
        yield event or "message", "\n".join(data_lines)


class LLMProvider(ABC):
    type_name: ClassVar[str] = ""
    needs_api_key: ClassVar[bool] = True
    env_key_hint: ClassVar[str] = ""
    max_retries: ClassVar[int] = 2

    def __init__(self, name: str, settings: ProviderSettings, transport: httpx.AsyncBaseTransport | None = None):
        self.name = name
        self.settings = settings
        self._transport = transport

    # ------------------------------------------------------------------ helpers
    @property
    def label(self) -> str:
        return self.settings.label or self.name

    @property
    def base_url(self) -> str:
        return (self.settings.base_url or DEFAULT_BASE_URLS.get(self.type_name, "")).rstrip("/")

    def api_key(self) -> str:
        key = (self.settings.api_key or "").strip()
        if not key and self.needs_api_key:
            hint = f" or set {self.env_key_hint}" if self.env_key_hint else ""
            raise LLMError(f"No API key configured for {self.label}. Add one in Settings{hint}.")
        return key

    def client(self, timeout: float | None = None) -> httpx.AsyncClient:
        seconds = timeout if timeout is not None else self.settings.timeout
        return httpx.AsyncClient(timeout=httpx.Timeout(seconds, connect=20.0), transport=self._transport)

    def connection_error(self, exc: Exception) -> str:
        return f"Could not reach {self.label} at {self.base_url}: {exc}"

    # ------------------------------------------------------------------ public API
    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        model: str,
        system: str | None = None,
        temperature: float | None = None,
        max_tokens: int = 4096,
        json_mode: bool = False,
        on_token: TokenCallback | None = None,
        purpose: str = "",
    ) -> LLMResponse:
        if not model:
            raise LLMError(f"No model selected for {self.label}. Choose one in Settings.")
        attempt = 0
        while True:
            emitted = False

            def _relay(delta: str) -> None:
                nonlocal emitted
                emitted = True
                if on_token:
                    on_token(delta)

            try:
                response = await self._complete(
                    messages,
                    model=model,
                    system=system,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    json_mode=json_mode,
                    on_token=_relay if on_token else None,
                    purpose=purpose,
                )
                response.text = strip_thinking(response.text)
                return response
            except httpx.TimeoutException:
                error = LLMError(f"{self.label} timed out after {self.settings.timeout:.0f}s", retryable=True)
            except httpx.TransportError as exc:
                error = LLMError(self.connection_error(exc), retryable=True)
            except LLMError as exc:
                error = exc
            if not error.retryable or emitted or attempt >= self.max_retries:
                raise error
            attempt += 1
            await asyncio.sleep(min(2**attempt, 10))

    @abstractmethod
    async def _complete(
        self,
        messages: list[ChatMessage],
        *,
        model: str,
        system: str | None,
        temperature: float | None,
        max_tokens: int,
        json_mode: bool,
        on_token: TokenCallback | None,
        purpose: str,
    ) -> LLMResponse: ...

    async def list_models(self) -> list[dict[str, Any]]:
        """Models offered in the UI. Providers with a listing API override this."""
        return [{"id": model} for model in self.settings.models]

    async def health(self, model: str) -> LLMResponse:
        return await self.complete(
            [ChatMessage("user", "Reply with the single word: OK")],
            model=model,
            max_tokens=512,
            temperature=None,
            purpose="health",
        )
