from pathlib import Path

import pytest

from lisa.core.config import load_settings
from lisa.core.exceptions import ConfigurationError


def test_load_valid_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    db_path = tmp_path / "data" / "lisa.sqlite3"
    log_path = tmp_path / "data" / "logs"

    (cfg_dir / "app.yaml").write_text(
        f"""
app:
  timezone: Europe/Kyiv
  database_path: {db_path.as_posix()}
  log_path: {log_path.as_posix()}
  conversation_completion_mode: timeout
  conversation_idle_timeout_minutes: 30
  pending_question_ttl_hours: null
telegram:
  allowed_user_ids: [123456789]
""",
        encoding="utf-8",
    )
    (cfg_dir / "llm.yaml").write_text(
        """
llm:
  provider: openai_compatible
  base_url: http://127.0.0.1:8081/v1
  model: local-model
  max_context_tokens: 8192
  reserve_for_response: 1024
""",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    (tmp_path / ".env").write_text("TELEGRAM_BOT_TOKEN=test-token\n", encoding="utf-8")

    settings = load_settings(config_dir=cfg_dir, require_bot_token=True)
    assert settings.telegram_bot_token == "test-token"
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "environment-token")
    settings = load_settings(config_dir=cfg_dir, require_bot_token=True)
    assert settings.telegram_bot_token == "environment-token"
    assert settings.telegram.allowed_user_ids == [123456789]
    assert settings.app.confirmation_demo_tool_enabled is False
    assert settings.app.background_demo_tool_enabled is False

    app_yaml = cfg_dir / "app.yaml"
    app_config = app_yaml.read_text(encoding="utf-8")
    app_config = app_config.replace(
        "pending_question_ttl_hours: null",
        "pending_question_ttl_hours: null\n"
        "  confirmation_demo_tool_enabled: true\n"
        "  background_demo_tool_enabled: true",
    )
    app_yaml.write_text(app_config, encoding="utf-8")
    demo_settings = load_settings(config_dir=cfg_dir, require_bot_token=True)
    assert demo_settings.app.confirmation_demo_tool_enabled is True
    assert demo_settings.app.background_demo_tool_enabled is True

    app_config = app_config.replace("allowed_user_ids: [123456789]", "allowed_user_ids: []")
    app_yaml.write_text(app_config, encoding="utf-8")
    with pytest.raises(ConfigurationError, match="allowed_user_ids"):
        load_settings(config_dir=cfg_dir, require_bot_token=True)
    assert settings.app.pending_question_ttl_hours is None


def test_rejects_implicit_type_coercion_and_invalid_budget(tmp_path: Path) -> None:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()

    (cfg_dir / "app.yaml").write_text(
        """
app:
  timezone: Europe/Kyiv
  database_path: data/lisa.sqlite3
  log_path: data/logs
telegram:
  allowed_user_ids: ["12345"]
""",
        encoding="utf-8",
    )
    (cfg_dir / "llm.yaml").write_text(
        """
llm:
  base_url: http://127.0.0.1:8081/v1
  model: local-model
  max_context_tokens: 4096
  reserve_for_response: 4096
""",
        encoding="utf-8",
    )

    with pytest.raises(ConfigurationError):
        load_settings(config_dir=cfg_dir, require_bot_token=False)