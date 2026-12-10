"""Configuration for Multi-Agent Coder.

Settings are layered; later layers win:

1. Packaged defaults      ``agentcoder/default_config.yaml``
2. Project config file    ``./agentcoder.yaml`` (or ``$AGENTCODER_CONFIG`` / ``--config``)
3. Programmatic overrides (tests, embedding applications)
4. UI overrides           ``<data_dir>/settings.json`` (written by the Settings panel)

API keys never live in ``settings.json``. They resolve in this order:
``<data_dir>/secrets.json`` (entered in the UI) -> config file -> environment variable.
"""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, ValidationError

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = PACKAGE_DIR / "default_config.yaml"

#: Environment variables checked for each built-in provider's API key.
DEFAULT_ENV_KEYS: dict[str, list[str]] = {
    "openai": ["OPENAI_API_KEY"],
    "anthropic": ["ANTHROPIC_API_KEY"],
    "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
    "grok": ["XAI_API_KEY", "GROK_API_KEY"],
}

#: Default endpoints. Kept here so the UI can show them as placeholders.
DEFAULT_BASE_URLS: dict[str, str] = {
    "ollama": "http://localhost:11434",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "grok": "https://api.x.ai/v1",
    "openai_compatible": "http://localhost:8000/v1",
}

#: Provider implementations that work without an API key.
KEYLESS_TYPES = {"ollama", "mock", "openai_compatible"}


class ProviderSettings(BaseModel):
    """Connection settings for one LLM provider."""

    type: str | None = None
    """Implementation to use (ollama, openai, anthropic, gemini, grok, openai_compatible, mock).
    Defaults to the provider's key, so custom gateways can reuse an implementation."""
    label: str = ""
    api_key: str | None = None
    api_key_env: str | None = None
    base_url: str | None = None
    models: list[str] = Field(default_factory=list)
    timeout: float = 600.0
    options: dict[str, Any] = Field(default_factory=dict)


class ModelChoice(BaseModel):
    provider: str = "ollama"
    model: str = ""
    temperature: float | None = 0.2
    max_tokens: int = 16384


class WorkflowSettings(BaseModel):
    task_pipeline: list[str] = Field(default_factory=lambda: ["code_search", "coder"])
    """Agents run, in order, for every planned task."""
    gates: list[str] = Field(default_factory=lambda: ["tester", "reviewer"])
    """Quality gates run over the whole project after the tasks. A blocked gate sends feedback to the coder."""
    short_circuit_gates: bool = True
    max_fix_iterations: int = 3
    max_tasks: int = 8
    require_plan_approval: bool = False
    require_merge_approval: bool = True


class HITLSettings(BaseModel):
    mode: Literal["auto", "always", "never"] = "auto"
    """auto: ask only when the Supervisor finds a blocking ambiguity. always: always confirm the
    requirements. never: never ask; the agents record assumptions instead."""
    max_questions: int = 5
    question_timeout_seconds: float | None = None


class TestingSettings(BaseModel):
    enabled: bool = True
    isolation: Literal["venv", "current"] = "venv"
    install_requirements: bool = True
    generate_tests_if_missing: bool = True
    timeout_seconds: int = 300
    install_timeout_seconds: int = 900
    pytest_args: list[str] = Field(default_factory=lambda: ["-q", "--tb=short", "-p", "no:cacheprovider"])


class ReviewSettings(BaseModel):
    enabled: bool = True
    llm_review: bool = True
    static_checks: bool = True
    ruff: bool = True
    block_on: list[str] = Field(default_factory=lambda: ["blocker", "major"])


class ContextSettings(BaseModel):
    max_brd_chars: int = 60000
    max_file_chars: int = 14000
    max_context_chars: int = 48000
    max_relevant_files: int = 8
    repo_map_chars: int = 8000


class ServerSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765


class Settings(BaseModel):
    default_model: ModelChoice = Field(default_factory=ModelChoice)
    agent_models: dict[str, ModelChoice] = Field(default_factory=dict)
    providers: dict[str, ProviderSettings] = Field(default_factory=dict)
    workflow: WorkflowSettings = Field(default_factory=WorkflowSettings)
    hitl: HITLSettings = Field(default_factory=HITLSettings)
    testing: TestingSettings = Field(default_factory=TestingSettings)
    review: ReviewSettings = Field(default_factory=ReviewSettings)
    context: ContextSettings = Field(default_factory=ContextSettings)
    server: ServerSettings = Field(default_factory=ServerSettings)
    data_dir: str = "~/.agentcoder"
    output_dir: str = "./output"
    prompts_dir: str | None = None
    custom_agents: dict[str, str] = Field(default_factory=dict)
    """Extra agents: name -> "package.module:ClassName" or "path/to/file.py:ClassName"."""
    custom_providers: dict[str, str] = Field(default_factory=dict)
    """Extra provider implementations: type -> "package.module:ClassName"."""


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base``.

    Dicts merge, everything else replaces. A ``None`` value in ``override`` removes the key,
    which is how the UI resets a value to its default.
    """
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _read_yaml(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def load_env_file(path: str | Path = ".env") -> list[str]:
    """Load ``KEY=VALUE`` lines from a .env file into the environment without overriding
    variables that are already set. Returns the names that were loaded."""
    path = Path(path)
    if not path.is_file():
        return []
    loaded = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class ConfigStore:
    """Loads, resolves and persists settings. One instance is shared by the server."""

    def __init__(
        self,
        config_path: str | Path | None = None,
        *,
        data_dir: str | Path | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self.config_path = self._find_config(config_path)
        self._data_dir_override = data_dir or os.environ.get("AGENTCODER_DATA_DIR")
        self._overrides = overrides or {}
        self.settings: Settings = Settings()
        self._secrets: dict[str, Any] = {}
        self.reload()

    # ------------------------------------------------------------------ loading
    @staticmethod
    def _find_config(explicit: str | Path | None) -> Path | None:
        if explicit:
            path = Path(explicit).expanduser()
            if not path.exists():
                raise FileNotFoundError(f"Config file not found: {path}")
            return path
        env = os.environ.get("AGENTCODER_CONFIG")
        if env:
            return Path(env).expanduser()
        for name in ("agentcoder.yaml", "agentcoder.yml"):
            candidate = Path.cwd() / name
            if candidate.exists():
                return candidate
        return None

    def _base_raw(self) -> dict[str, Any]:
        raw = _read_yaml(DEFAULT_CONFIG_PATH)
        if self.config_path and self.config_path.exists():
            raw = deep_merge(raw, _read_yaml(self.config_path))
        raw = deep_merge(raw, self._overrides)
        if self._data_dir_override:
            raw["data_dir"] = str(self._data_dir_override)
        return raw

    def reload(self) -> None:
        with self._lock:
            raw = self._base_raw()
            data_dir = Path(str(raw.get("data_dir") or "~/.agentcoder")).expanduser()
            raw = deep_merge(raw, _read_json(data_dir / "settings.json"))
            if self._data_dir_override:
                raw["data_dir"] = str(self._data_dir_override)
            self.settings = Settings.model_validate(raw)
            self._secrets = _read_json(self.secrets_path)

    # ------------------------------------------------------------------ paths
    @property
    def data_dir(self) -> Path:
        path = Path(self.settings.data_dir).expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def output_dir(self) -> Path:
        return Path(self.settings.output_dir).expanduser().resolve()

    @property
    def overrides_path(self) -> Path:
        return Path(self.settings.data_dir).expanduser() / "settings.json"

    @property
    def secrets_path(self) -> Path:
        return Path(self.settings.data_dir).expanduser() / "secrets.json"

    # ------------------------------------------------------------------ resolution
    def provider_names(self) -> list[str]:
        return list(self.settings.providers.keys())

    def provider_settings(self, name: str) -> ProviderSettings:
        """Return a copy of a provider's settings with its API key and endpoint resolved."""
        base = self.settings.providers.get(name)
        if base is None:
            raise KeyError(f"Unknown provider '{name}'. Configure it under 'providers' first.")
        resolved = base.model_copy(deep=True)
        resolved.type = resolved.type or name
        resolved.label = resolved.label or name
        secret = (self._secrets.get(name) or {}).get("api_key")
        if secret:
            resolved.api_key = secret
        elif not resolved.api_key:
            env_names = [resolved.api_key_env] if resolved.api_key_env else DEFAULT_ENV_KEYS.get(name, [])
            for env_name in env_names:
                if env_name and os.environ.get(env_name):
                    resolved.api_key = os.environ[env_name]
                    break
        if not resolved.base_url and resolved.type == "ollama" and os.environ.get("OLLAMA_HOST"):
            resolved.base_url = os.environ["OLLAMA_HOST"]
        return resolved

    def key_source(self, name: str) -> str | None:
        if (self._secrets.get(name) or {}).get("api_key"):
            return "settings"
        provider = self.settings.providers.get(name)
        if provider and provider.api_key:
            return "config"
        env_names = [provider.api_key_env] if provider and provider.api_key_env else DEFAULT_ENV_KEYS.get(name, [])
        if any(env and os.environ.get(env) for env in env_names):
            return "environment"
        return None

    def resolve_model(self, agent: str | None = None, run_override: ModelChoice | None = None) -> ModelChoice:
        """Model for an agent: per-agent override > per-run choice > default model."""
        override = self.settings.agent_models.get(agent or "")
        if override and override.model:
            return override
        if run_override and run_override.model:
            return run_override
        return self.settings.default_model

    def provider_label(self, name: str) -> str:
        provider = self.settings.providers.get(name)
        return (provider.label if provider and provider.label else name) or name

    # ------------------------------------------------------------------ public view & updates
    def public(self) -> dict[str, Any]:
        """Settings safe to send to the browser: API keys are replaced by hints."""
        with self._lock:
            data = self.settings.model_dump(mode="json")
            for name, provider in data.get("providers", {}).items():
                resolved = self.provider_settings(name)
                key = resolved.api_key or ""
                provider.pop("api_key", None)
                provider["type"] = resolved.type
                provider["has_key"] = bool(key)
                provider["key_hint"] = f"…{key[-4:]}" if len(key) > 8 else ("set" if key else "")
                provider["key_source"] = self.key_source(name)
                provider["needs_key"] = resolved.type not in KEYLESS_TYPES
                provider["base_url"] = resolved.base_url
                provider["default_base_url"] = DEFAULT_BASE_URLS.get(resolved.type or name, "")
            data["paths"] = {
                "data_dir": str(Path(self.settings.data_dir).expanduser()),
                "output_dir": str(self.output_dir),
                "config_file": str(self.config_path) if self.config_path else None,
            }
            return data

    def update(self, patch: dict[str, Any]) -> None:
        """Apply a partial update from the UI. API keys go to secrets.json, the rest to settings.json."""
        with self._lock:
            patch = copy.deepcopy(patch or {})
            patch.pop("paths", None)
            secrets = _read_json(self.secrets_path)
            for name, provider_patch in (patch.get("providers") or {}).items():
                if not isinstance(provider_patch, dict):
                    continue
                for read_only in ("has_key", "key_hint", "key_source", "needs_key", "default_base_url"):
                    provider_patch.pop(read_only, None)
                if "api_key" in provider_patch:
                    key = (provider_patch.pop("api_key") or "").strip()
                    if key:
                        secrets.setdefault(name, {})["api_key"] = key
                    elif name in secrets:
                        secrets[name].pop("api_key", None)
            overrides = deep_merge(_read_json(self.overrides_path), patch)
            try:
                Settings.model_validate(deep_merge(self._base_raw(), overrides))
            except ValidationError as exc:
                raise ValueError(f"Invalid settings: {exc}") from exc
            _write_json(self.overrides_path, overrides)
            _write_json(self.secrets_path, {k: v for k, v in secrets.items() if v})
            self.reload()
