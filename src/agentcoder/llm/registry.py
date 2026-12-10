"""Provider registry: maps a provider ``type`` to its implementation class."""

from __future__ import annotations

import importlib

import httpx

from ..config import ProviderSettings
from .anthropic import AnthropicProvider
from .base import LLMProvider
from .gemini import GeminiProvider
from .mock import MockProvider
from .ollama import OllamaProvider
from .openai_compat import GrokProvider, OpenAICompatibleProvider, OpenAIProvider

PROVIDER_TYPES: dict[str, type[LLMProvider]] = {
    "ollama": OllamaProvider,
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
    "grok": GrokProvider,
    "openai_compatible": OpenAICompatibleProvider,
    "mock": MockProvider,
}


def register_provider(type_name: str, cls: type[LLMProvider]) -> None:
    """Make a custom provider implementation available under ``type_name``."""
    if not issubclass(cls, LLMProvider):
        raise TypeError(f"{cls!r} must subclass LLMProvider")
    PROVIDER_TYPES[type_name] = cls


def load_custom_providers(spec: dict[str, str]) -> None:
    for type_name, target in (spec or {}).items():
        module_name, _, attr = target.partition(":")
        cls = getattr(importlib.import_module(module_name), attr)
        register_provider(type_name, cls)


def create_provider(
    name: str, settings: ProviderSettings, transport: httpx.AsyncBaseTransport | None = None
) -> LLMProvider:
    type_name = settings.type or name
    cls = PROVIDER_TYPES.get(type_name)
    if cls is None:
        raise KeyError(f"Unknown provider type '{type_name}'. Known: {', '.join(sorted(PROVIDER_TYPES))}")
    return cls(name, settings, transport=transport)
