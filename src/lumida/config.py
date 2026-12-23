"""Application settings, loaded from environment variables (prefix ``LUMIDA_``) or ``.env``.

Every variable is documented in ``.env.example``. Secrets are ``SecretStr`` so they
never appear in reprs or logs; read them with ``.get_secret_value()`` only at the
point of use.

Names from before the rename to Lumida (``AIDE_DATABASE_URL`` ...) keep working: they're
read after the ``LUMIDA_`` ones, so an existing ``.env`` needs no change.
"""

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from dotenv import dotenv_values
from pydantic import SecretStr, ValidationError
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]
LogFormat = Literal["text", "json"]
# "none" = AI features off (everything else still works). More providers plug in here.
LLMProvider = Literal["none", "openai", "gemini"]
# Where "open a ticket" for an incident goes (0.5). "none" = the button isn't offered.
TicketService = Literal["none", "github", "jira"]
# Sign in with an identity provider (0.6). "none" = email and password only.
SsoProvider = Literal["none", "google", "oidc"]

ENV_PREFIX = "LUMIDA_"
LEGACY_ENV_PREFIX = "AIDE_"  # the product's working name until 2026-10-14


class _LegacyPrefixSource(PydanticBaseSettingsSource):
    """``AIDE_*`` variables (process environment, then ``.env``), used only for settings
    that no ``LUMIDA_*`` variable sets."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        return None, field_name, False  # values come from __call__

    def __call__(self) -> dict[str, Any]:
        env_file = self.config.get("env_file")
        from_file: dict[str, str | None] = {}
        if isinstance(env_file, str) and Path(env_file).exists():
            from_file = dotenv_values(env_file)
        values: dict[str, Any] = {}
        for name in self.settings_cls.model_fields:
            key = LEGACY_ENV_PREFIX + name.upper()
            value = os.environ.get(key) or from_file.get(key)
            if value:
                values[name] = value
        return values


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Metadata store (our Postgres). Required: no default, so a missing value fails loudly.
    database_url: SecretStr

    log_level: LogLevel = "INFO"
    log_format: LogFormat = "text"  # "json" for log collectors (lumida serve)

    # Connections to customer databases are configured per data source (Stage 1.3),
    # not as global settings.

    # The messy test lab's own database (Stage 1.2). Never a customer database.
    lab_database_url: SecretStr | None = None

    # Alerting: where the alerts of a source without a webhook of its own go (Slack,
    # Teams, Discord, Google Chat or any https endpoint; see alerting/notifier.py).
    alert_webhook_url: SecretStr | None = None
    slack_webhook_url: SecretStr | None = None  # older name for the same setting; still read

    # Never connect anywhere except the customer's own databases: no Slack, no AI provider,
    # whatever else is configured. For networks where nothing may leave.
    offline: bool = False

    # AI-assisted discovery (Stage 2). Only proposals; checks never call the LLM.
    # The customer's own provider, model and key. "openai" = any OpenAI-compatible service
    # (hosted, or a model on their own machines: Ollama, LM Studio, vLLM) at llm_base_url.
    llm_provider: LLMProvider = "none"
    llm_model: str | None = None  # None = the provider's default (see reasoning/llm.py)
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None  # "openai": e.g. http://localhost:11434/v1 (Ollama)
    llm_timeout_seconds: float = 120.0
    gemini_api_key: SecretStr | None = None  # older name for the Gemini key; still read

    # Tickets for incidents (0.5), in the team's own tracker. Off unless set.
    tickets: TicketService = "none"
    github_repo: str | None = None  # owner/name, e.g. acme/data-platform
    github_token: SecretStr | None = None  # fine-grained token with "Issues: write"
    github_api_url: str = "https://api.github.com"  # GitHub Enterprise: https://HOST/api/v3
    jira_url: str | None = None  # e.g. https://acme.atlassian.net
    jira_project: str | None = None  # the project key, e.g. DATA
    jira_email: str | None = None  # Jira Cloud: with an API token; empty = a Server/DC PAT
    jira_api_token: SecretStr | None = None
    jira_issue_type: str = "Bug"

    # Single sign-on (0.6): "Sign in with Google" (Google Workspace or personal Gmail) or
    # any OpenID Connect provider (Okta, Microsoft Entra ID, Keycloak, Auth0, ...).
    sso_provider: SsoProvider = "none"
    sso_client_id: str | None = None
    sso_client_secret: SecretStr | None = None
    sso_issuer: str | None = None  # "oidc": e.g. https://login.example.com/realms/acme
    sso_label: str | None = None  # the button's text; default "Sign in with Google" / "SSO"
    # Only these email domains may sign in (comma-separated, e.g. "acme.com,gmail.com");
    # empty = any domain, for people who already have a Lumida account.
    sso_allowed_domains: str = ""
    # "viewer"/"reviewer": a first sign-in from an allowed domain creates the account with
    # this role. "none" (default): only people an admin added can sign in.
    sso_new_user_role: Literal["none", "viewer", "reviewer"] = "none"
    sso_only: bool = False  # true: no password logins in the web app (API keys still work)

    # The self-hosted service (`lumida serve`, Stage 4.1).
    scheduler_tick_seconds: float = 60.0  # how often it checks what's due
    job_poll_seconds: float = 2.0  # how soon "run now" etc. from the web app start (4.5)
    health_host: str = "127.0.0.1"  # 0.0.0.0 to reach /healthz from outside the container
    health_port: int = 8080  # 0 = no health endpoint

    # The API (Stage 4.2) with personal logins (4.3; create people with `lumida user add`).
    api_enabled: bool = True  # inside `lumida serve`
    api_host: str = "127.0.0.1"  # the image sets 0.0.0.0; compose publishes it on localhost only
    api_port: int = 8000
    session_hours: float = 12.0  # how long a login lasts
    login_max_failures: int = 5  # wrong passwords in a row before the account is locked
    login_lockout_minutes: float = 15.0
    login_attempts_per_minute: int = 10  # per client address; 0 = no limit
    login_attempts_per_hour: int = 20  # per email; 0 = no limit
    # Stricter API keys (both off by default): ask for the password again to make one, and
    # cap how many days a key works (0 = keys may work until revoked).
    api_key_needs_password: bool = False
    api_key_max_days: int = 0
    # Where people open Lumida, e.g. https://lumida.example.com behind your TLS proxy: its
    # host is allowed (setting it turns the host check on), and with https the login
    # cookie is always Secure (plus HSTS).
    public_url: str | None = None
    allowed_hosts: str = ""  # turns the host check on; comma-separated, "*" = any host
    trusted_proxies: str | None = None  # proxy addresses whose X-Forwarded-* to believe
    api_docs: bool = True  # /api/docs and /api/openapi.json (false: off; Swagger uses a CDN)

    @property
    def ai_enabled(self) -> bool:
        """Whether to offer AI features (a provider is set and offline mode is off)."""
        return self.llm_provider != "none" and not self.offline

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # Earlier sources win: arguments, LUMIDA_* (env, then .env), then legacy AIDE_*.
        legacy = _LegacyPrefixSource(settings_cls)
        return init_settings, env_settings, dotenv_settings, legacy, file_secret_settings


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings. Tests should construct ``Settings()`` directly instead."""
    return Settings()


def is_offline() -> bool:
    """Offline mode, also where full settings can't load (e.g. a test without a store)."""
    try:
        return get_settings().offline
    except ValidationError:
        value = os.environ.get("LUMIDA_OFFLINE") or os.environ.get("AIDE_OFFLINE") or ""
        return value.strip().lower() in {"1", "true", "yes", "on"}
