from __future__ import annotations

from pathlib import Path

import pytest
from helpers import make_config

from agentcoder.config import ConfigStore

ENV_VARS = [
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "XAI_API_KEY",
    "GROK_API_KEY", "OLLAMA_HOST", "AGENTCODER_CONFIG", "AGENTCODER_DATA_DIR",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Isolate every test from the developer's keys, config files and data directory."""
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def config(tmp_path: Path) -> ConfigStore:
    return make_config(tmp_path)
