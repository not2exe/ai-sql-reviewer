from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError


class ConfigError(RuntimeError):
    """Configuration cannot be loaded safely."""


class MigrationsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: str
    postgres_version: str = "17"
    timeout_seconds: int = Field(default=120, gt=0)
    database_url_env: str = Field(default="DATABASE_URL", pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")


class LLMConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    api_key_env: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    api_base: str | None = None
    temperature: float = Field(default=0, ge=0, le=2)
    timeout_seconds: int = Field(default=60, gt=0)
    max_retries: int = Field(default=2, ge=0, le=10)

    def api_key(self) -> str:
        value = os.environ.get(self.api_key_env)
        if not value:
            raise ConfigError(
                f"Required API key environment variable {self.api_key_env!r} is not set"
            )
        return value


class ReviewConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agents: list[str] = Field(
        default_factory=lambda: ["performance", "architecture", "correctness"]
    )
    minimum_confidence: float = Field(default=0.65, ge=0, le=1)
    max_findings: int = Field(default=10, gt=0, le=100)


class OutputConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: str = "markdown"


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dialect: str = "postgres"
    migrations: MigrationsConfig
    llm: LLMConfig
    review: ReviewConfig = Field(default_factory=ReviewConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)


def load_config(path: Path = Path(".ai-sql-reviewer.yml")) -> AppConfig:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"Cannot read configuration file {path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}") from exc
    try:
        return AppConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"Invalid configuration in {path}: {exc}") from exc
