from __future__ import annotations

import os
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, model_validator

from lisa.core.exceptions import ConfigurationError


class StrictBaseModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

class AppSection(StrictBaseModel):
    timezone: str = "Europe/Kyiv"
    database_path: str = "data/lisa.sqlite3"
    log_path: str = "data/logs"
    conversation_completion_mode: Literal["timeout", "manual"] = "timeout"
    conversation_idle_timeout_minutes: int | None = 30
    pending_question_ttl_hours: int | float | None = 24
    confirmation_demo_tool_enabled: bool = False
    background_demo_tool_enabled: bool = False

    @model_validator(mode="after")
    def validate_semantics(self) -> AppSection:
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Invalid timezone: {self.timezone}") from exc

        if self.conversation_completion_mode == "timeout":
            if (
                self.conversation_idle_timeout_minutes is None
                or self.conversation_idle_timeout_minutes <= 0
            ):
                raise ValueError(
                    "conversation_idle_timeout_minutes must be > 0 when mode is 'timeout'"
                )

        if self.pending_question_ttl_hours is not None and self.pending_question_ttl_hours <= 0:
            raise ValueError("pending_question_ttl_hours must be > 0 or null")

        return self


class TelegramSection(StrictBaseModel):
    allowed_user_ids: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_user_ids(self) -> TelegramSection:
        if any(uid <= 0 for uid in self.allowed_user_ids):
            raise ValueError("allowed_user_ids must contain only positive integers")
        return self

class LLMRolesConfig(StrictBaseModel):
    surface_enabled: bool = False
    reflection_enabled: bool = True
    prompts: dict[str, str] = Field(default_factory=dict)


class AppConfigFile(StrictBaseModel):
    app: AppSection
    telegram: TelegramSection


class LLMCapabilities(StrictBaseModel):
    streaming: bool = True
    tool_calling: bool = True
    json_mode: bool = False
    parallel_tool_calls: bool = False
    reasoning: bool = False


class LLMSection(StrictBaseModel):
    provider: Literal["openai_compatible"] = "openai_compatible"
    base_url: HttpUrl
    model: str = Field(min_length=1)
    request_timeout_seconds: int | float = Field(gt=0, default=180)
    max_retries: int = Field(ge=0, default=2)
    streaming: bool = True
    temperature: float = Field(ge=0.0, le=2.0, default=0.7)
    max_context_tokens: int = Field(gt=0, default=32768)
    reserve_for_response: int = Field(gt=0, default=4096)
    capabilities: LLMCapabilities = Field(default_factory=LLMCapabilities)
    roles: LLMRolesConfig = Field(default_factory=LLMRolesConfig)

    @model_validator(mode="after")
    def validate_budget(self) -> LLMSection:
        if self.reserve_for_response >= self.max_context_tokens:
            raise ValueError("reserve_for_response must be less than max_context_tokens")
        return self


class LLMConfigFile(StrictBaseModel):
    llm: LLMSection


class Settings(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    app: AppSection
    telegram: TelegramSection
    llm: LLMSection
    telegram_bot_token: str | None = Field(default=None, repr=False)
    llm_api_key: str = Field(default="local", repr=False)


def _read_yaml(path: Path) -> dict:
    if not path.exists():
        raise ConfigurationError(f"Configuration file not found: {path}")
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Invalid YAML syntax in {path}: {exc}") from exc
    if not isinstance(content, dict):
        raise ConfigurationError(f"Configuration file {path} must contain a YAML mapping")
    return content


def _check_writable_dir(target_path: Path, label: str) -> None:
    directory = target_path if target_path.suffix == "" else target_path.parent
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ConfigurationError(
            f"Cannot create directory for {label} ({directory}): {exc}"
        ) from exc
    if not os.access(directory, os.R_OK | os.W_OK):
        raise ConfigurationError(f"Directory for {label} is not readable/writable: {directory}")


def load_settings(config_dir: Path = Path("config"), require_bot_token: bool = True) -> Settings:
    load_dotenv(Path(".env"), override=False)
    try:
        app_raw = _read_yaml(config_dir / "app.yaml")
        llm_raw = _read_yaml(config_dir / "llm.yaml")

        app_cfg = AppConfigFile.model_validate(app_raw)
        llm_cfg = LLMConfigFile.model_validate(llm_raw)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(loc) for loc in err['loc'])}: {err['msg']}"
            for err in exc.errors()
        )
        raise ConfigurationError(f"Configuration validation failed: {details}") from exc

    _check_writable_dir(Path(app_cfg.app.database_path), "app.database_path")
    _check_writable_dir(Path(app_cfg.app.log_path), "app.log_path")

    if require_bot_token and not app_cfg.telegram.allowed_user_ids:
        raise ConfigurationError(
            "Configuration telegram.allowed_user_ids must include at least one Telegram user ID"
        )

    bot_token = os.getenv("TELEGRAM_BOT_TOKEN")
    if require_bot_token and (not bot_token or not bot_token.strip()):
        raise ConfigurationError("Environment variable TELEGRAM_BOT_TOKEN is required")

    llm_api_key = os.getenv("LLM_API_KEY", "local")

    return Settings(
        app=app_cfg.app,
        telegram=app_cfg.telegram,
        llm=llm_cfg.llm,
        telegram_bot_token=bot_token,
        llm_api_key=llm_api_key,
    )