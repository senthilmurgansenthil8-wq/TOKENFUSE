"""
Application configuration loaded from environment variables.

All settings have safe defaults so the app starts without any .env file.
Secrets (e.g. real API keys) would be added here as SecretStr fields
and read from the environment – never hard-coded.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "TOKENFUSE Gateway"
    app_version: str = "0.1.0"
    environment: str = "development"
    log_level: str = "INFO"
    # Placeholder – real provider keys would live here as SecretStr
    # openai_api_key: SecretStr = SecretStr("")


settings = Settings()
