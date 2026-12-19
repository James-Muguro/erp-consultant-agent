"""
Configuration settings for Tarzyna.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import ClassVar, List, Optional

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


# ---------------------------------------------------------------------------
# Repository root, resolved from this file's location
# ---------------------------------------------------------------------------
# `src/config/settings.py` → parent `src/config` → parent `src` → parent root.
# Computed from `__file__` (an absolute path once imported) rather than from
# the process's current working directory, so the value is stable no matter
# where the process was launched from.
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    """Application settings loaded from environment variables.

    Cross-field invariants (enforced by validators below):
      * At least one LLM provider must be fully configured.
      * SerpApi key is required only when `enable_google_search` is on.
      * The per-phase timeout must be at least as long as the worst-case
        LLM fallback chain.
      * Email transport configuration is required when email delivery is
        enabled, and differs by `email_provider`: SMTP fields for
        `smtp`, HTTP API fields for `http_api`. Only the fields for the
        selected transport are required; the other transport's fields
        may be left unset.
      * SMTP must use exactly one of TLS or SSL, and at least one when
        email delivery is enabled with the SMTP transport.
      * Secure cookies are required outside the development environment.

    Provider model identifiers are environment-driven only. There are no
    hardcoded production model names or defaults anywhere in this file.

    Path anchoring: output_dir, logs_dir, and the .env file location are
    all resolved against _REPO_ROOT, not the process's current working
    directory.
    """

    model_config = SettingsConfigDict(
        env_file=str(_REPO_ROOT / '.env'),
        env_file_encoding='utf-8',
        case_sensitive=False,
        extra='ignore',
    )

    # ------------------------------------------------------------------ #
    # LLM provider credentials
    # ------------------------------------------------------------------ #
    gemini_api_key: Optional[str] = Field(
        None, description="Gemini API Key (primary, free tier)"
    )
    groq_api_key: Optional[str] = Field(
        None, description="Groq API Key (secondary, free tier)"
    )
    openai_api_key: Optional[str] = Field(
        None, description="OpenAI API Key (tertiary, paid)"
    )
    anthropic_api_key: Optional[str] = Field(
        None, description="Anthropic API Key (quaternary, paid)"
    )
    nvidia_api_key: Optional[str] = Field(
        None, description="NVIDIA NIM API Key (OpenAI-compatible)"
    )
    nvidia_base_url: str = Field(
        default="https://integrate.api.nvidia.com/v1",
        description="NVIDIA NIM OpenAI-compatible API base URL",
    )
    llm_provider_order: str = Field(
        default="gemini,groq,openai,anthropic,nvidia",
        description=(
            "Comma-separated LLM provider order. Omit providers known to be "
            "unavailable in a deployment, or set nvidia alone for an NVIDIA-only demo."
        ),
    )

    # ------------------------------------------------------------------ #
    # Model identifiers
    # ------------------------------------------------------------------ #
    gemini_model: Optional[str] = Field(
        None,
        description="Gemini model ID (from GEMINI_MODEL; no built-in default)",
    )
    groq_model: Optional[str] = Field(
        None,
        description="Groq model ID (from GROQ_MODEL; no built-in default)",
    )
    openai_model: Optional[str] = Field(
        None,
        description="OpenAI model ID (from OPENAI_MODEL; no built-in default)",
    )
    anthropic_model: Optional[str] = Field(
        None,
        description="Anthropic model ID (from ANTHROPIC_MODEL; no built-in default)",
    )
    nvidia_model: Optional[str] = Field(
        None,
        description="NVIDIA model ID (from NVIDIA_MODEL; no built-in default)",
    )

    # ------------------------------------------------------------------ #
    # SerpApi (optional feature)
    # ------------------------------------------------------------------ #
    enable_google_search: bool = Field(
        default=True,
        description="Enables Google Search tool; requires serpapi_api_key when true",
    )
    serpapi_api_key: Optional[str] = Field(
        None, description="SerpApi API Key; required only when enable_google_search=True"
    )

    # ------------------------------------------------------------------ #
    # LLM generation defaults
    # ------------------------------------------------------------------ #
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    max_tokens: int = Field(
        default=8192, gt=0,
        description="Default max output tokens. Agents may request more for "
                    "long structured outputs (requirements, process maps, "
                    "solution designs, test suites) via max(settings.max_tokens, N).",
    )

    # ------------------------------------------------------------------ #
    # Phase / LLM call timeouts
    # ------------------------------------------------------------------ #
    timeout_seconds: int = Field(default=300, gt=0)

    llm_call_timeout_seconds: int = Field(
        default=60, gt=0,
        description="Per-attempt timeout for a single provider call",
    )
    llm_retry_attempts: int = Field(
        default=2, gt=0,
        description="Retry attempts per provider before falling to the next tier",
    )
    llm_total_timeout_seconds: int = Field(
        default=180, gt=0,
        description="Aggregate budget for the entire provider fallback chain. "
                    "Must be <= timeout_seconds.",
    )
    llm_max_concurrent_calls: int = Field(
        default=16, gt=0,
        description="Bounded size of the shared thread pool for timeout-wrapped "
                    "LLM calls.",
    )

    # ------------------------------------------------------------------ #
    # Agent / runtime
    # ------------------------------------------------------------------ #
    max_iterations: int = Field(default=10, gt=0)

    # ------------------------------------------------------------------ #
    # Logging
    # ------------------------------------------------------------------ #
    log_level: str = Field(default="INFO")
    log_format: str = Field(default="json")

    # ------------------------------------------------------------------ #
    # Memory
    # ------------------------------------------------------------------ #
    memory_enabled: bool = Field(default=True)
    max_memory_items: int = Field(default=100, gt=0)
    max_conversation_history_items: int = Field(
        default=200, gt=0,
        description="Maximum conversation turns kept per session before oldest "
                    "entries are trimmed",
    )

    # ------------------------------------------------------------------ #
    # Application
    # ------------------------------------------------------------------ #
    project_name: str = Field(default="Tarzyna")
    environment: str = Field(default="development")
    frontend_base_url: Optional[str] = Field(
        default=None,
        description="Public base URL of the frontend, used to build links "
                    "in emails (verification, password reset). No trailing "
                    "slash. Required outside development. When unset in "
                    "development, the first ALLOWED_ORIGINS entry is used.",
    )

    # ------------------------------------------------------------------ #
    # Directories
    # ------------------------------------------------------------------ #
    output_dir: str = Field(default="output")
    logs_dir: str = Field(default="logs")

    # ------------------------------------------------------------------ #
    # Database
    # ------------------------------------------------------------------ #
    database_url: str = Field(default="sqlite:///output/erp_agent.db")

    # ------------------------------------------------------------------ #
    # Object storage (S3-compatible)
    # ------------------------------------------------------------------ #
    s3_bucket_name: Optional[str] = Field(default=None)
    s3_access_key_id: Optional[str] = Field(default=None)
    s3_secret_access_key: Optional[str] = Field(default=None)
    s3_region: str = Field(default="auto")
    s3_endpoint_url: Optional[str] = Field(default=None)
    max_upload_size_mb: int = Field(default=15, gt=0)

    # ------------------------------------------------------------------ #
    # API security
    # ------------------------------------------------------------------ #
    api_auth_key: Optional[str] = Field(
        default=None,
        description="Deprecated: static shared API key. Superseded by per-user "
                    "JWT auth (see jwt_secret_key). Kept only so old .env files "
                    "don't fail to load; no endpoint checks it anymore.",
    )
    allowed_origins: str = Field(
        default="http://localhost:3000,http://localhost:8000",
        description="Comma-separated list of allowed CORS origins",
    )
    csrf_trusted_origins: Optional[str] = Field(
        default=None,
        description="Comma-separated origins trusted for cookie-authenticated CSRF requests. "
                    "Defaults to allowed_origins when unset.",
    )
    trusted_proxy_hops: int = Field(
        default=0, ge=0,
        description="Number of trusted reverse proxies in front of the app.",
    )
    max_request_body_mb: int = Field(
        default=25, gt=0,
        description="Maximum Content-Length for non-upload endpoints.",
    )

    # ================================================================== #
    # Authentication
    # ================================================================== #
    # JWT (access tokens)
    # ------------------------------------------------------------------ #
    jwt_secret_key: str = Field(
        ...,
        description="Secret key used to sign access tokens - required, no "
                    "default. Must be at least 32 characters.",
    )
    jwt_algorithm: str = Field(
        default="HS256",
        description="Fixed JWT signing algorithm. Validated at import time "
                    "against an allowlist; 'none' is never accepted. The "
                    "algorithm is never read from the token header.",
    )
    # ------------------------------------------------------------------ #
    # Access token TTL
    # ------------------------------------------------------------------ #
    # Phase 1 locked architecture: JWT access tokens are SHORT-LIVED.
    # The default is 15 minutes, matching the locked architecture.
    # Deployments with an explicit ACCESS_TOKEN_EXPIRE_MINUTES in their
    # environment keep their configured value; only the built-in default
    # changed. Access tokens are still accepted until they expire even
    # after this change - existing sessions continue to work.
    access_token_expire_minutes: int = Field(
        default=15, gt=0, le=1440,
        description="Access-token lifetime in minutes (default 15). Bounded "
                    "at 1440 (24h); short-lived tokens are paired with the "
                    "server-side revocable refresh flow.",
    )
    refresh_token_expire_days: int = Field(
        default=30, gt=0, le=365,
        description="Refresh-token lifetime in days. Refresh tokens are "
                    "opaque, stored server-side, and revocable.",
    )
    pending_auth_expire_minutes: int = Field(
        default=10, gt=0, le=60,
        description="Lifetime of the pre-authentication state issued between "
                    "password verification and OTP verification. Short-lived; "
                    "the pre-auth credential grants NO authenticated API "
                    "access on its own.",
    )

    # ------------------------------------------------------------------ #
    # Email OTP (MFA)
    # ------------------------------------------------------------------ #
    otp_length: int = Field(
        default=6, ge=4, le=10,
        description="Number of digits in an email OTP. Cryptographically "
                    "generated; not a sequence or timestamp.",
    )
    otp_expire_minutes: int = Field(
        default=10, gt=0, le=60,
        description="OTP lifetime in minutes. Short expiry is a core "
                    "brute-force defence alongside attempt limits.",
    )
    otp_max_attempts: int = Field(
        default=5, gt=0, le=20,
        description="Maximum failed OTP verification attempts per issued "
                    "code before the code is invalidated.",
    )
    otp_resend_interval_seconds: int = Field(
        default=60, ge=0, le=3600,
        description="Minimum interval between OTP resends for the same "
                    "pending-auth flow. Enforced at the service layer; also "
                    "paired with endpoint-level rate limiting.",
    )

    # ------------------------------------------------------------------ #
    # Email verification and password reset
    # ------------------------------------------------------------------ #
    email_verification_expire_hours: int = Field(
        default=24, gt=0, le=168,
        description="Lifetime of an email-verification token in hours.",
    )
    password_reset_expire_minutes: int = Field(
        default=30, gt=0, le=1440,
        description="Lifetime of a password-reset token in minutes.",
    )

    # ------------------------------------------------------------------ #
    # Progressive login protection (account-level)
    # ------------------------------------------------------------------ #
    # Account-level backstop. Endpoint-level rate limiting is the primary
    # control; these values shape the account-level response. Lockout is
    # time-bounded and reset on successful authentication, so an attacker
    # cannot permanently disable an account through this mechanism alone.
    login_max_failed_attempts: int = Field(
        default=10, gt=0, le=100,
        description="Consecutive failed password attempts before the "
                    "account is temporarily locked.",
    )
    login_lockout_duration_minutes: int = Field(
        default=15, gt=0, le=1440,
        description="Duration of the temporary account lockout once the "
                    "failed-attempt threshold is reached.",
    )

    # ------------------------------------------------------------------ #
    # Authentication cookies
    # ------------------------------------------------------------------ #
    # Refresh credentials are delivered as Secure, HttpOnly cookies. The
    # HttpOnly flag is hardcoded True wherever the cookie is set - it is
    # NOT configurable here, because a value of False for an auth cookie
    # is always a security defect and offering it as an option invites
    # accidental misconfiguration.
    auth_cookie_secure: bool = Field(
        default=True,
        description="Set the Secure flag on authentication cookies. Must "
                    "remain True outside development; the validator below "
                    "enforces that.",
    )
    auth_cookie_samesite: str = Field(
        default="lax",
        description="SameSite attribute for auth cookies: 'strict', 'lax', "
                    "or 'none'. 'none' additionally requires "
                    "auth_cookie_secure=True (browser rule).",
    )
    auth_cookie_domain: Optional[str] = Field(
        default=None,
        description="Cookie Domain attribute. Leave unset to scope cookies "
                    "to the exact request host.",
    )
    auth_cookie_path: str = Field(
        default="/",
        description="Cookie Path attribute.",
    )
    auth_refresh_cookie_name: str = Field(
        default="erp_refresh_token",
        description="Name of the HttpOnly refresh-credential cookie.",
    )
    auth_csrf_cookie_name: str = Field(
        default="erp_csrf_token",
        description="Name of the CSRF double-submit cookie. Read by the "
                    "frontend and echoed in the CSRF header.",
    )
    auth_csrf_header_name: str = Field(
        default="X-CSRF-Token",
        description="Name of the header the frontend uses to echo the "
                    "CSRF cookie value on state-changing requests.",
    )

    # ------------------------------------------------------------------ #
    # Email delivery — transport selection
    # ------------------------------------------------------------------ #
    # There are exactly two supported transports: SMTP and HTTP API.
    # `email_provider` selects which one src.email.service dispatches to;
    # it never names a vendor. A given vendor is a configuration of one
    # of these two transports (e.g. Gmail and Outlook both configure
    # 'smtp'; Brevo, SendGrid, and Postmark's non-signing APIs configure
    # 'http_api'). Vendors requiring request-signing (AWS SES's HTTP
    # API) or OAuth2 token exchange (Microsoft Graph) are out of scope
    # for the 'http_api' transport - those need their own module.
    email_delivery_enabled: bool = Field(
        default=False,
        description="Master gate for email sending. When False, no "
                    "transport's configuration is validated and no email is "
                    "sent. Set to True (and fully configure the selected "
                    "email_provider) to enable email verification, "
                    "password reset, and MFA flows.",
    )
    email_provider: str = Field(
        default="smtp",
        description="Which transport src.email.service dispatches to: "
                    "'smtp' or 'http_api'. Only that transport's "
                    "configuration fields are required when "
                    "email_delivery_enabled is True.",
    )

    # ------------------------------------------------------------------ #
    # Email delivery — SMTP transport
    # ------------------------------------------------------------------ #
    # Works with any standard SMTP server (Gmail, Outlook/Microsoft 365,
    # Zoho, a corporate relay, a vendor's own SMTP endpoint) purely
    # through these fields; src/email/smtp_provider.py never names a
    # vendor. Required only when email_provider == 'smtp'.
    #
    # Gmail-specific notes, since Gmail is a common first choice here:
    #   * The sending account MUST have 2-Step Verification enabled.
    #   * Authentication uses an APP PASSWORD, not the account password.
    #   * Gmail enforces daily sending limits (roughly a few hundred per
    #     day for a personal account; lower for a fresh account).
    #   * Deliverability and reputation are materially weaker than a
    #     dedicated transactional email provider - consider the
    #     'http_api' transport with a provider such as Brevo, SendGrid,
    #     or Postmark for production volume.
    #
    # No credentials are hardcoded; all values come from the environment.
    smtp_host: Optional[str] = Field(
        default=None,
        description="SMTP server hostname. For Gmail: smtp.gmail.com.",
    )
    smtp_port: int = Field(
        default=587, gt=0, le=65535,
        description="SMTP server port. Gmail uses 587 (STARTTLS) or "
                    "465 (implicit TLS).",
    )
    smtp_username: Optional[str] = Field(
        default=None,
        description="SMTP username. For Gmail, the full email address of "
                    "the sending account.",
    )
    smtp_password: Optional[str] = Field(
        default=None,
        description="SMTP password. For Gmail, an APP PASSWORD generated "
                    "after enabling 2-Step Verification on the account.",
    )
    smtp_from_address: Optional[str] = Field(
        default=None,
        description="Sender address used in the From header. For Gmail, "
                    "must match (or be an alias of) smtp_username.",
    )
    smtp_use_tls: bool = Field(
        default=True,
        description="Use STARTTLS on the connection (upgrade an ordinary "
                    "SMTP connection to TLS). Mutually exclusive with "
                    "smtp_use_ssl.",
    )
    smtp_use_ssl: bool = Field(
        default=False,
        description="Use implicit TLS (SMTPS). Mutually exclusive with "
                    "smtp_use_tls.",
    )

    # ------------------------------------------------------------------ #
    # Email delivery — HTTP API transport
    # ------------------------------------------------------------------ #
    # Works with any transactional email API that accepts a JSON POST
    # body and a static auth header (Brevo, SendGrid, Postmark, Mailgun,
    # and most others) purely through these fields;
    # src/email/http_api_provider.py never names a vendor. Required
    # only when email_provider == 'http_api'.
    #
    # email_http_body_template is the vendor's JSON payload shape, with
    # {{to}}, {{subject}}, {{body}}, {{from_email}}, {{from_name}}, and
    # {{api_key}} as substitutable placeholders - substitution happens
    # on the parsed JSON structure, not on raw text, so a subject or
    # body containing quotes or newlines cannot break the payload.
    email_http_api_url: Optional[str] = Field(
        default=None,
        description="The vendor's send-email endpoint URL.",
    )
    email_http_api_key: Optional[str] = Field(
        default=None,
        description="API key used to authenticate to the vendor's endpoint. "
                    "Never logged.",
    )
    email_http_from_address: Optional[str] = Field(
        default=None,
        description="Sender address, substituted into the request as "
                    "{{from_email}}.",
    )
    email_http_from_name: Optional[str] = Field(
        default=None,
        description="Sender display name, substituted into the request as "
                    "{{from_name}}. Optional - leave unset if the vendor "
                    "does not require it.",
    )
    email_http_body_template: Optional[str] = Field(
        default=None,
        description="The vendor's JSON request-body shape, as a JSON "
                    "string, with {{to}}/{{subject}}/{{body}}/{{from_email}}/"
                    "{{from_name}}/{{api_key}} placeholders. Must parse as "
                    "valid JSON.",
    )
    email_http_extra_headers: Optional[str] = Field(
        default=None,
        description="Optional additional request headers, as a JSON "
                    "object string. Values may also use the same "
                    "placeholders as email_http_body_template. Must parse "
                    "as valid JSON when set.",
    )
    email_http_auth_header_name: Optional[str] = Field(
        default=None,
        description="Name of the HTTP header carrying the API key (e.g. "
                    "'api-key', 'Authorization'). Defaults to 'api-key' at "
                    "the provider layer when unset.",
    )
    email_http_auth_header_prefix: Optional[str] = Field(
        default=None,
        description="Optional prefix prepended to the API key in the auth "
                    "header (e.g. 'Bearer ' for an Authorization header). "
                    "Defaults to no prefix at the provider layer when "
                    "unset.",
    )

    # ------------------------------------------------------------------ #
    # Properties
    # ------------------------------------------------------------------ #
    @property
    def allowed_origins_list(self) -> List[str]:
        return [origin.strip() for origin in self.allowed_origins.split(",") if origin.strip()]

    @property
    def csrf_trusted_origins_list(self) -> List[str]:
        origins = self.csrf_trusted_origins
        if origins is None:
            return self.allowed_origins_list
        return [origin.strip() for origin in origins.split(",") if origin.strip()]

    @property
    def object_storage_configured(self) -> bool:
        return bool(self.s3_bucket_name and self.s3_access_key_id and self.s3_secret_access_key)

    @property
    def configured_llm_providers(self) -> List[str]:
        """Ordered list of fully configured providers enabled by configuration."""
        configured = {
            "gemini": bool(self.gemini_api_key and self.gemini_model),
            "groq": bool(self.groq_api_key and self.groq_model),
            "openai": bool(self.openai_api_key and self.openai_model),
            "anthropic": bool(self.anthropic_api_key and self.anthropic_model),
            "nvidia": bool(self.nvidia_api_key and self.nvidia_model),
        }
        return [
            provider for provider in self.llm_provider_order_list
            if configured[provider]
        ]

    @property
    def llm_provider_order_list(self) -> List[str]:
        """Normalized provider order used by non-streaming and streaming calls."""
        return [provider.strip().lower() for provider in self.llm_provider_order.split(",")]

    @property
    def unconfigured_llm_providers(self) -> List[str]:
        """Ordered list of providers that are not fully configured."""
        configured = set(self.configured_llm_providers)
        return [
            p for p in ("gemini", "groq", "openai", "anthropic", "nvidia")
            if p not in configured
        ]

    @property
    def smtp_configured(self) -> bool:
        """True when every SMTP field required to actually send is set.
        Independent of email_delivery_enabled/email_provider - a caller
        can be enabled and pointed at the SMTP transport but
        misconfigured, in which case this returns False and the startup
        validator would already have raised."""
        return bool(
            self.smtp_host
            and self.smtp_username
            and self.smtp_password
            and self.smtp_from_address
        )

    @property
    def email_http_api_configured(self) -> bool:
        """True when every HTTP API field required to actually send is
        set. Independent of email_delivery_enabled/email_provider, same
        rationale as smtp_configured. Does not validate that
        email_http_body_template/email_http_extra_headers parse as JSON
        - that check lives in http_api_provider.validate_configuration,
        which is the single source of truth for HTTP API readiness."""
        return bool(
            self.email_http_api_url
            and self.email_http_api_key
            and self.email_http_from_address
            and self.email_http_body_template
        )

    @property
    def resolved_frontend_base_url(self) -> str:
        """Base URL for links in emails. Explicit setting first; the
        first allowed origin only as a development convenience."""
        if self.frontend_base_url:
            return self.frontend_base_url
        origins = self.allowed_origins_list
        return origins[0] if origins else ""

    # ------------------------------------------------------------------ #
    # Validators
    # ------------------------------------------------------------------ #
    _WEAK_JWT_SECRETS: ClassVar[set] = {
        "generate_a_long_random_secret_here",
        "changeme", "change_me", "secret", "your-secret-key",
        "your_secret_key_here", "insecure", "development",
        "your key here",
    }

    @field_validator("jwt_secret_key")
    @classmethod
    def _validate_jwt_secret_strength(cls, v: str) -> str:
        """Reject placeholder or short JWT secrets at startup. Preserved
        verbatim from the previous implementation, with one addition to
        the blocklist: 'your key here', which is the value used in the
        shipped .env.example."""
        if v.strip().lower() in cls._WEAK_JWT_SECRETS:
            raise ValueError(
                "JWT_SECRET_KEY is set to a known placeholder/example value. "
                "Generate a real one: openssl rand -hex 32"
            )
        if len(v) < 32:
            raise ValueError(
                f"JWT_SECRET_KEY must be at least 32 characters (got {len(v)}). "
                "Generate one: openssl rand -hex 32"
            )
        return v

    @field_validator("frontend_base_url")
    @classmethod
    def _normalize_frontend_base_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        normalized = v.strip().rstrip("/")
        if not normalized:
            return None
        if not normalized.startswith(("http://", "https://")):
            raise ValueError(
                "FRONTEND_BASE_URL must start with http:// or https:// "
                f"(got {v!r})."
            )
        return normalized

    @field_validator(
        "gemini_model", "groq_model", "openai_model", "anthropic_model",
        "nvidia_model",
    )
    @classmethod
    def _validate_model_name(cls, v: Optional[str]) -> Optional[str]:
        """Model identifiers are environment-driven only."""
        if v is None:
            return None
        stripped = v.strip()
        if not stripped:
            raise ValueError(
                "model name must be a non-empty string (empty and "
                "whitespace-only values are rejected)"
            )
        if any(c.isspace() for c in stripped):
            raise ValueError(f"model name must not contain whitespace: {v!r}")
        return stripped

    @field_validator("nvidia_base_url")
    @classmethod
    def _validate_nvidia_base_url(cls, v: str) -> str:
        normalized = (v or "").strip().rstrip("/")
        if not normalized.startswith(("http://", "https://")):
            raise ValueError(
                "NVIDIA_BASE_URL must start with http:// or https://."
            )
        return normalized

    @field_validator("llm_provider_order")
    @classmethod
    def _validate_llm_provider_order(cls, value: str) -> str:
        providers = [provider.strip().lower() for provider in value.split(",")]
        allowed = {"gemini", "groq", "openai", "anthropic", "nvidia"}
        if (
            not providers
            or any(not provider or provider not in allowed for provider in providers)
            or len(providers) != len(set(providers))
        ):
            raise ValueError(
                "LLM_PROVIDER_ORDER must be a comma-separated list of unique "
                "providers: gemini, groq, openai, anthropic, nvidia."
            )
        return ",".join(providers)

    @field_validator("email_provider")
    @classmethod
    def _validate_email_provider(cls, v: str) -> str:
        """The transport name is validated here, independent of whether
        email delivery is enabled, so a typo in EMAIL_PROVIDER is caught
        at startup even in a deployment that hasn't turned on email
        delivery yet."""
        normalized = (v or "").strip().lower()
        if normalized not in ("smtp", "http_api"):
            raise ValueError(
                f"EMAIL_PROVIDER must be 'smtp' or 'http_api' (got {v!r})."
            )
        return normalized

    @field_validator("output_dir", "logs_dir")
    @classmethod
    def _make_paths_absolute(cls, v: str) -> str:
        """Resolve relative directory paths against the repository root."""
        path = Path(v)
        if path.is_absolute():
            return str(path)
        return str((_REPO_ROOT / path).resolve())

    @field_validator("auth_cookie_samesite")
    @classmethod
    def _normalize_auth_cookie_samesite(cls, v: str) -> str:
        """Normalize to lowercase and restrict to the three values
        browsers recognize. Any other value is rejected rather than
        passed through to a Set-Cookie header where it would be silently
        ignored."""
        normalized = (v or "").strip().lower()
        if normalized not in ("strict", "lax", "none"):
            raise ValueError(
                "auth_cookie_samesite must be one of 'strict', 'lax', "
                f"'none' (got {v!r})"
            )
        return normalized

    @model_validator(mode="after")
    def _require_at_least_one_llm_provider(self) -> "Settings":
        """At least one complete LLM provider must be configured."""
        if not self.configured_llm_providers:
            raise ValueError(
                "At least one complete LLM provider must be configured. Each "
                "provider requires BOTH an API key AND a model identifier."
            )
        return self

    @model_validator(mode="after")
    def _require_serpapi_when_search_enabled(self) -> "Settings":
        """SerpApi is a feature-gated dependency."""
        if self.enable_google_search and not self.serpapi_api_key:
            raise ValueError(
                "SERPAPI_API_KEY is required when ENABLE_GOOGLE_SEARCH is true."
            )
        return self

    @model_validator(mode="after")
    def _check_timeout_budget(self) -> "Settings":
        """The per-phase timeout must accommodate the aggregate LLM
        fallback budget."""
        if self.llm_total_timeout_seconds > self.timeout_seconds:
            raise ValueError(
                f"llm_total_timeout_seconds ({self.llm_total_timeout_seconds}s) "
                f"must not exceed timeout_seconds ({self.timeout_seconds}s)."
            )
        return self

    @model_validator(mode="after")
    def _validate_auth_cookie_security(self) -> "Settings":
        """Cookie security rules that must not be silently weakened.

        * SameSite=None requires Secure=True (browsers reject the
          combination outright, so failing here is clearer than a silent
          no-op in the Set-Cookie header).
        * Outside development, Secure must be True. Development is exempt
          so a developer testing over a plain-HTTP non-localhost host can
          still receive the cookie; every other environment must be
          served over HTTPS with Secure cookies.
        """
        if self.auth_cookie_samesite == "none" and not self.auth_cookie_secure:
            raise ValueError(
                "auth_cookie_samesite='none' requires auth_cookie_secure=True "
                "(browsers reject SameSite=None without Secure)."
            )
        if self.environment != "development" and not self.auth_cookie_secure:
            raise ValueError(
                f"auth_cookie_secure must be True when environment is "
                f"{self.environment!r}. Secure cookies are required outside "
                "development."
            )
        return self

    @model_validator(mode="after")
    def _validate_smtp_tls_ssl(self) -> "Settings":
        """TLS and SSL modes are mutually exclusive. At least one must be
        in use when email delivery is enabled with the SMTP transport
        specifically - this check no longer fires for the http_api
        transport, which has no TLS/SSL concept of its own (httpx
        handles TLS transparently over HTTPS)."""
        if self.smtp_use_tls and self.smtp_use_ssl:
            raise ValueError(
                "smtp_use_tls and smtp_use_ssl are mutually exclusive."
            )
        if (
            self.email_delivery_enabled
            and self.email_provider == "smtp"
            and not (self.smtp_use_tls or self.smtp_use_ssl)
        ):
            raise ValueError(
                "SMTP must use TLS or SSL when email_delivery_enabled is "
                "True and email_provider is 'smtp'."
            )
        return self

    @model_validator(mode="after")
    def _validate_email_transport_when_enabled(self) -> "Settings":
        """Require a complete configuration for whichever transport is
        selected, when email delivery is enabled. The error names every
        missing field for that transport so the operator can fix the
        configuration in one pass rather than one variable at a time.
        The other transport's fields are never required, regardless of
        whether they happen to be set."""
        if not self.email_delivery_enabled:
            return self

        missing: List[str] = []
        if self.email_provider == "smtp":
            if not self.smtp_host:
                missing.append("smtp_host")
            if not self.smtp_username:
                missing.append("smtp_username")
            if not self.smtp_password:
                missing.append("smtp_password")
            if not self.smtp_from_address:
                missing.append("smtp_from_address")
        elif self.email_provider == "http_api":
            if not self.email_http_api_url:
                missing.append("email_http_api_url")
            if not self.email_http_api_key:
                missing.append("email_http_api_key")
            if not self.email_http_from_address:
                missing.append("email_http_from_address")
            if not self.email_http_body_template:
                missing.append("email_http_body_template")

        if missing:
            raise ValueError(
                f"email_delivery_enabled=True with email_provider="
                f"{self.email_provider!r} requires the following settings: "
                + ", ".join(missing) + "."
            )
        return self

    @model_validator(mode="after")
    def _require_frontend_base_url_outside_development(self) -> "Settings":
        """A deployed environment must say where its frontend lives.
        Falling back to a dev default there produces dead links in
        real users' inboxes."""
        if self.environment != "development" and not self.frontend_base_url:
            raise ValueError(
                f"FRONTEND_BASE_URL must be set when environment is "
                f"{self.environment!r}."
            )
        return self

    # ------------------------------------------------------------------ #
    # Startup helpers
    # ------------------------------------------------------------------ #
    def init_directories(self) -> None:
        """Create output, log, and SQLite parent directories."""
        os.makedirs(self.output_dir, exist_ok=True)
        os.makedirs(self.logs_dir, exist_ok=True)

        if self.database_url.startswith("sqlite:///"):
            db_path = self.database_url[len("sqlite:///"):]
            if db_path and db_path != ":memory:":
                db_p = Path(db_path)
                if not db_p.is_absolute():
                    db_p = _REPO_ROOT / db_p
                parent = db_p.parent
                if parent and str(parent):
                    os.makedirs(parent, exist_ok=True)

    def describe_llm_configuration(self) -> dict:
        """Log-friendly summary of the effective LLM routing."""
        configured = self.configured_llm_providers
        return {
            "providers": configured,
            "unconfigured_providers": self.unconfigured_llm_providers,
            "models": {
                "gemini": self.gemini_model,
                "groq": self.groq_model,
                "openai": self.openai_model,
                "anthropic": self.anthropic_model,
                "nvidia": self.nvidia_model,
            },
            "timeouts": {
                "phase_seconds": self.timeout_seconds,
                "llm_call_seconds": self.llm_call_timeout_seconds,
                "llm_total_seconds": self.llm_total_timeout_seconds,
                "llm_retry_attempts": self.llm_retry_attempts,
            },
            "provider_order": self.llm_provider_order_list,
            "concurrency": {
                "llm_max_concurrent_calls": self.llm_max_concurrent_calls,
            },
            "paths": {
                "output_dir": self.output_dir,
                "logs_dir": self.logs_dir,
            },
        }


class AgentConfig:
    """Configuration for individual agents."""

    def __init__(
        self,
        name: str,
        description: str,
        temperature: float = 0.7,
        max_iterations: int = 5,
        tools: Optional[List[str]] = None,
    ):
        self.name = name
        self.description = description
        self.temperature = temperature
        self.max_iterations = max_iterations
        self.tools = tools or []


REQUIREMENTS_AGENT_CONFIG = AgentConfig(
    name="Requirements Gathering Agent",
    description="Analyzes stakeholder inputs and generates comprehensive requirement documents",
    temperature=0.5,
    max_iterations=5,
    tools=["google_search", "document_analyzer"],
)

PROCESS_MAPPING_AGENT_CONFIG = AgentConfig(
    name="Process Mapping Agent",
    description="Creates detailed business process maps and workflow diagrams",
    temperature=0.4,
    max_iterations=5,
    tools=["process_visualizer", "erp_knowledge_base"],
)

SOLUTION_DESIGN_AGENT_CONFIG = AgentConfig(
    name="Solution Design Agent",
    description="Designs ERP solutions based on requirements and best practices",
    temperature=0.6,
    max_iterations=5,
    tools=["erp_knowledge_base", "google_search"],
)

QA_TESTING_AGENT_CONFIG = AgentConfig(
    name="QA Testing Agent",
    description="Generates comprehensive QA test cases and test scripts",
    temperature=0.3,
    max_iterations=5,
    tools=["test_case_generator"],
)

UAT_TESTING_AGENT_CONFIG = AgentConfig(
    name="UAT Testing Agent",
    description="Creates user acceptance testing scenarios and test scripts",
    temperature=0.4,
    max_iterations=5,
    tools=["test_case_generator", "erp_knowledge_base"],
)

TRAINING_AGENT_CONFIG = AgentConfig(
    name="Training & Documentation Agent",
    description="Creates user manuals, training guides, and process documentation",
    temperature=0.5,
    max_iterations=5,
    tools=["document_generator", "process_visualizer"],
)


# Global settings instance
settings = Settings()