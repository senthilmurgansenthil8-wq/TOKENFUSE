"""
Application configuration loaded from environment variables.

All settings have safe defaults so the app starts without any .env file.
Secrets (e.g. real API keys) would be added here as SecretStr fields
and read from the environment – never hard-coded.
"""

from __future__ import annotations

from pydantic import SecretStr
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
    # SQLite database path for the persistent usage ledger.
    # Relative paths are resolved from the working directory at startup.
    # Use ":memory:" to disable file persistence (useful in tests).
    db_path: str = "data/usage.db"
    # Optional PostgreSQL connection string (e.g. Render DATABASE_URL).
    # When set, PostgresLedgerDB is used instead of SQLite.
    database_url: SecretStr = SecretStr("")

    # External AI provider credentials (read from environment/.env; never logged).
    openai_api_key: SecretStr = SecretStr("")
    openai_base_url: str = "https://api.openai.com/v1"
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_base_url: str = "https://api.anthropic.com/v1"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    gemini_model: str = "gemini-3.5-flash-lite"
    # Local Ollama zero-API-cost provider (leave OLLAMA_BASE_URL empty on public Render)
    ollama_base_url: str = ""
    ollama_model: str = "llama3.2"
    ollama_timeout_seconds: float = 60.0
    ollama_num_ctx: int = 4096
    ollama_keep_alive: str = "5m"
    ollama_max_concurrent_requests: int = 1
    ai_request_timeout_seconds: float = 30.0

    # Phase 5 / Consolidated Local Auth:
    # auth_mode:
    #   "none"    (legacy local dev only — forbidden in production)
    #   "dev"     (dev-only passwordless HMAC test auth — forbidden in production)
    #   "local"   (application-managed PBKDF2-SHA256 + HS256 JWT; requires AUTH_SECRET >= 32 chars in production)
    #   "cognito" (Amazon Cognito RS256 JWKS)
    auth_mode: str = "none"
    auth_secret: SecretStr = SecretStr("")
    auth_token_ttl_seconds: int = 3600
    # Optional Google OAuth 2.0 / OpenID Connect (Authorization Code + PKCE).
    # Client secret is strictly backend-only and never exposed to the frontend.
    google_oauth_client_id: str = ""
    google_oauth_client_secret: SecretStr = SecretStr("")
    google_oauth_redirect_uri: str = ""
    cognito_region: str = ""
    cognito_user_pool_id: str = ""
    cognito_app_client_id: str = ""
    cognito_domain: str = ""
    cognito_admin_group: str = "admin"
    dev_auth_secret: SecretStr = SecretStr("")
    # Public API protection
    max_request_bytes: int = 1_048_576
    auth_rate_limit_per_minute: int = 30
    api_rate_limit_per_minute: int = 120
    # CORS: comma-separated exact origins permitted to call this API
    # cross-origin from a browser.  Wildcards are never honoured (the
    # parser drops "*" outright), credentials are not enabled, and the
    # default list only covers local frontend development servers.
    # Example env override:
    #   CORS_ORIGINS=http://localhost:3000,https://app.example.com
    cors_origins: str = (
        "http://localhost:3000,"
        "http://127.0.0.1:3000,"
        "http://localhost:5173,"
        "http://127.0.0.1:5173,"
        "https://senthilmurgansenthil8-wq.github.io"
    )


settings = Settings()
