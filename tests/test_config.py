import json

import pytest

from agentcoder.config import ConfigStore, ModelChoice


def test_defaults(tmp_path):
    config = ConfigStore(data_dir=tmp_path / "data")
    assert config.settings.default_model.provider == "ollama"
    assert {"ollama", "openai", "anthropic", "gemini", "grok", "mock"} <= set(config.settings.providers)
    assert config.settings.workflow.require_merge_approval is True


def test_project_config_file_is_picked_up(tmp_path):
    (tmp_path / "agentcoder.yaml").write_text(
        "default_model:\n  provider: anthropic\n  model: claude-sonnet-5-5\nworkflow:\n  max_fix_iterations: 1\n"
    )
    config = ConfigStore(data_dir=tmp_path / "data")
    assert config.config_path is not None
    assert config.settings.default_model.model == "claude-sonnet-5-5"
    assert config.settings.workflow.max_fix_iterations == 1
    assert config.settings.workflow.require_merge_approval is True  # untouched defaults survive


def test_api_keys_go_to_secrets_and_are_masked(tmp_path):
    config = ConfigStore(data_dir=tmp_path / "data")
    secret = "sk-test-0123456789abcdef"
    config.update({"providers": {"openai": {"api_key": secret}}, "default_model": {"provider": "openai", "model": "gpt-5"}})

    assert secret not in (tmp_path / "data" / "settings.json").read_text()
    assert json.loads((tmp_path / "data" / "secrets.json").read_text())["openai"]["api_key"] == secret
    public = config.public()
    assert secret not in json.dumps(public)
    assert public["providers"]["openai"] | {"key_hint": "…cdef", "has_key": True, "key_source": "settings"} == public["providers"]["openai"]
    assert config.provider_settings("openai").api_key == secret

    # A fresh store (new process) sees the same settings.
    again = ConfigStore(data_dir=tmp_path / "data")
    assert again.settings.default_model.provider == "openai"
    assert again.provider_settings("openai").api_key == secret

    config.update({"providers": {"openai": {"api_key": ""}}})
    assert config.public()["providers"]["openai"]["has_key"] is False


def test_environment_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "env-key-123456789")
    config = ConfigStore(data_dir=tmp_path / "data")
    assert config.key_source("anthropic") == "environment"
    assert config.provider_settings("anthropic").api_key == "env-key-123456789"
    assert config.key_source("openai") is None


def test_base_url_override_and_reset(tmp_path):
    config = ConfigStore(data_dir=tmp_path / "data")
    config.update({"providers": {"openai": {"base_url": "https://gateway.example.com/v1"}}})
    assert config.provider_settings("openai").base_url == "https://gateway.example.com/v1"
    config.update({"providers": {"openai": {"base_url": None}}})
    assert config.provider_settings("openai").base_url in (None, "")


def test_invalid_patch_is_rejected_and_not_saved(tmp_path):
    config = ConfigStore(data_dir=tmp_path / "data")
    with pytest.raises(ValueError):
        config.update({"hitl": {"mode": "sometimes"}})
    assert config.settings.hitl.mode == "auto"
    assert not (tmp_path / "data" / "settings.json").exists()


def test_model_resolution_order(tmp_path):
    config = ConfigStore(data_dir=tmp_path / "data", overrides={
        "default_model": {"provider": "ollama", "model": "qwen3:8b"},
        "agent_models": {"coder": {"provider": "anthropic", "model": "claude-opus-5-5"}},
    })
    run_choice = ModelChoice(provider="openai", model="gpt-5")
    assert config.resolve_model("coder", run_choice).model == "claude-opus-5-5"
    assert config.resolve_model("tester", run_choice).model == "gpt-5"
    assert config.resolve_model("tester").model == "qwen3:8b"


def test_env_file_loading(tmp_path, monkeypatch):
    import os

    from agentcoder.config import load_env_file

    monkeypatch.setenv("XAI_API_KEY", "from-shell")
    (tmp_path / ".env").write_text('# comment\nexport OPENAI_API_KEY="sk-from-dotenv"\nXAI_API_KEY=from-file\nEMPTY=\n')
    try:
        assert load_env_file(tmp_path / ".env") == ["OPENAI_API_KEY"]
        assert os.environ["OPENAI_API_KEY"] == "sk-from-dotenv" and os.environ["XAI_API_KEY"] == "from-shell"
    finally:
        os.environ.pop("OPENAI_API_KEY", None)
