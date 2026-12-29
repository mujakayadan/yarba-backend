"""Application settings and configuration."""

import json
import os
import re
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _is_test_env() -> bool:
    return (
        os.environ.get("ENVIRONMENT", "").lower() == "test"
        or os.environ.get("APP_ENV", "").lower() == "test"
    )


def _ensure_directory(path: Path) -> Path:
    if not _is_test_env():
        path.mkdir(parents=True, exist_ok=True)
    return path


def _comma_separated_values(*values: str) -> frozenset[str]:
    return frozenset(
        item.strip() for value in values for item in value.split(",") if item.strip()
    )


def _parse_str_list(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return [item.strip() for item in value.split(",")]
    return value


def _url_matches_domain(url: str, domain: str) -> bool:
    """Return True if any host in ``url`` equals or is a subdomain of ``domain``."""
    normalized_url = url.strip()
    normalized_domain = domain.strip().lower().rstrip(".")
    if not normalized_url or not normalized_domain:
        return False

    candidate = normalized_url if "://" in normalized_url else f"//{normalized_url}"
    try:
        netloc = urlsplit(candidate).netloc
    except ValueError:
        return False

    if not netloc:
        return False

    # Strip optional userinfo (user:pass@) and inspect each comma-separated host.
    authority = netloc.rsplit("@", 1)[-1]
    for host_entry in authority.split(","):
        entry = host_entry.strip()
        if not entry:
            continue
        try:
            host = (urlsplit(f"//{entry}").hostname or "").rstrip(".").lower()
        except ValueError:
            continue
        if host == normalized_domain or host.endswith(f".{normalized_domain}"):
            return True
    return False


PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILES: tuple[Path, ...] = (
    () if _is_test_env() else (PROJECT_ROOT / ".env.local", PROJECT_ROOT / ".env")
)


def _settings_config(
    *, env_prefix: str = "", extra_nested: bool = False
) -> SettingsConfigDict:
    cfg: SettingsConfigDict = {
        "env_file": ENV_FILES,
        "env_file_encoding": "utf-8",
        "case_sensitive": False,
        "env_prefix": env_prefix,
        "populate_by_name": True,
        "extra": "ignore",
    }
    if extra_nested:
        cfg["env_nested_delimiter"] = "__"
    return cfg


class DatabaseSettings(BaseSettings):
    model_config = _settings_config(env_prefix="MONGODB_")

    url: str = Field(
        default="mongodb://localhost:27017",
        validation_alias=AliasChoices("MONGODB_URI", "URI"),
    )
    name: str = Field(
        default="rbt",
        validation_alias=AliasChoices("MONGODB_DATABASE", "DATABASE"),
    )
    min_pool_size: int = 10
    max_pool_size: int = 100
    connection_timeout_ms: int = 30000
    server_selection_timeout_ms: int = 20000
    socket_timeout_ms: int = 60000
    retry_writes: bool = True
    retry_reads: bool = True


class AuthSettings(BaseSettings):
    model_config = _settings_config()

    jwt_secret_key: SecretStr = Field(
        default=SecretStr("your-secret-key"), validation_alias="JWT_SECRET_KEY"
    )
    jwt_algorithm: str = Field(default="HS256", validation_alias="JWT_ALGORITHM")
    jwt_access_token_expire_minutes: int = Field(
        default=1440, gt=0, validation_alias="JWT_ACCESS_TOKEN_EXPIRE_MINUTES"
    )
    jwt_native_access_token_expire_minutes: int = Field(
        default=15, gt=0, validation_alias="JWT_NATIVE_ACCESS_TOKEN_EXPIRE_MINUTES"
    )
    jwt_refresh_token_expire_days: int = Field(
        default=30, gt=0, validation_alias="JWT_REFRESH_TOKEN_EXPIRE_DAYS"
    )
    password_reset_token_expire_minutes: int = Field(
        default=60, gt=0, validation_alias="PASSWORD_RESET_TOKEN_EXPIRE_MINUTES"
    )
    email_verification_token_expire_minutes: int = Field(
        default=1440, gt=0, validation_alias="EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES"
    )
    refresh_cookie_name: str = Field(
        default="yarba_refresh", validation_alias="REFRESH_COOKIE_NAME"
    )
    refresh_cookie_domain: str | None = Field(
        default=None, validation_alias="REFRESH_COOKIE_DOMAIN"
    )
    refresh_cookie_secure: bool = Field(
        default=True, validation_alias="REFRESH_COOKIE_SECURE"
    )
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = Field(
        default="lax", validation_alias="REFRESH_COOKIE_SAMESITE"
    )
    refresh_cookie_path: str = Field(
        default="/api/v1/auth/password", validation_alias="REFRESH_COOKIE_PATH"
    )
    oauth_nonce_cookie_name: str = Field(
        default="yarba_oauth_nonce",
        min_length=1,
        validation_alias="OAUTH_NONCE_COOKIE_NAME",
    )
    oauth_nonce_cookie_secure: bool = Field(
        default=True, validation_alias="OAUTH_NONCE_COOKIE_SECURE"
    )
    oauth_nonce_cookie_samesite: Literal["lax"] = Field(
        default="lax", validation_alias="OAUTH_NONCE_COOKIE_SAMESITE"
    )
    oauth_nonce_cookie_path: str = Field(
        default="/api/v1/auth/oauth", validation_alias="OAUTH_NONCE_COOKIE_PATH"
    )
    oauth_nonce_cookie_max_age_seconds: int = Field(
        default=600,
        ge=300,
        le=600,
        validation_alias="OAUTH_NONCE_COOKIE_MAX_AGE_SECONDS",
    )
    oauth_google_web_audiences: str = Field(
        default="", validation_alias="OAUTH_GOOGLE_WEB_AUDIENCES"
    )
    oauth_google_ios_audiences: str = Field(
        default="", validation_alias="OAUTH_GOOGLE_IOS_AUDIENCES"
    )
    oauth_google_android_audiences: str = Field(
        default="", validation_alias="OAUTH_GOOGLE_ANDROID_AUDIENCES"
    )
    oauth_apple_audiences: str = Field(
        default="", validation_alias="OAUTH_APPLE_AUDIENCES"
    )
    oauth_google_jwks_url: str = Field(
        default="https://www.googleapis.com/oauth2/v3/certs",
        validation_alias="OAUTH_GOOGLE_JWKS_URL",
    )
    oauth_apple_jwks_url: str = Field(
        default="https://appleid.apple.com/auth/keys",
        validation_alias="OAUTH_APPLE_JWKS_URL",
    )
    oauth_google_issuers: str = Field(
        default="https://accounts.google.com,accounts.google.com",
        validation_alias="OAUTH_GOOGLE_ISSUERS",
    )
    oauth_apple_issuer: str = Field(
        default="https://appleid.apple.com", validation_alias="OAUTH_APPLE_ISSUER"
    )
    oauth_jwks_cache_ttl_seconds: int = Field(
        default=3600, gt=0, validation_alias="OAUTH_JWKS_CACHE_TTL_SECONDS"
    )
    application_data_encryption_key: SecretStr = Field(
        default=SecretStr(""), validation_alias="APPLICATION_DATA_ENCRYPTION_KEY"
    )
    api_base_url: str = Field(
        default="http://localhost:8000", validation_alias="API_BASE_URL"
    )
    email_verification_path: str = Field(
        default="/verify-email", validation_alias="EMAIL_VERIFICATION_PATH"
    )
    password_reset_path: str = Field(
        default="/reset-password", validation_alias="PASSWORD_RESET_PATH"
    )

    @property
    def google_oauth_audience_allowlist(self) -> frozenset[str]:
        return _comma_separated_values(
            self.oauth_google_web_audiences,
            self.oauth_google_ios_audiences,
            self.oauth_google_android_audiences,
        )

    @property
    def apple_oauth_audience_allowlist(self) -> frozenset[str]:
        return _comma_separated_values(self.oauth_apple_audiences)

    @property
    def google_oauth_issuer_allowlist(self) -> frozenset[str]:
        return _comma_separated_values(self.oauth_google_issuers)

    @model_validator(mode="after")
    def validate_refresh_cookie_security(self) -> Self:
        if self.refresh_cookie_samesite == "none" and not self.refresh_cookie_secure:
            raise ValueError(
                "REFRESH_COOKIE_SECURE must be true when REFRESH_COOKIE_SAMESITE is none"
            )
        if self.oauth_nonce_cookie_path != "/api/v1/auth/oauth":
            raise ValueError("OAUTH_NONCE_COOKIE_PATH must be /api/v1/auth/oauth")
        if self.oauth_nonce_cookie_name == self.refresh_cookie_name:
            raise ValueError(
                "OAUTH_NONCE_COOKIE_NAME must differ from REFRESH_COOKIE_NAME"
            )
        return self

    @field_validator("api_base_url")
    @classmethod
    def validate_api_base_url(cls, v: str) -> str:
        if not re.match(r"^https?://", v):
            v = f"http://{v}"
        return v.rstrip("/")


class LLMSettings(BaseSettings):
    model_config = _settings_config()

    openai_api_key: str | None = Field(default=None, validation_alias="OPENAI_API_KEY")
    anthropic_api_key: str | None = Field(
        default=None, validation_alias="ANTHROPIC_API_KEY"
    )
    gemini_api_key: str | None = Field(default=None, validation_alias="GEMINI_API_KEY")
    default_model: str = Field(
        default="gpt-6.2-sol",
        validation_alias=AliasChoices("LLM_DEFAULT_MODEL", "DEFAULT_MODEL"),
    )
    fast_model: str = Field(
        default="gpt-6-luna",
        validation_alias="LLM_FAST_MODEL",
    )
    temperature: float = 0.1
    max_tokens: int = 12000
    moderation_model: str = Field(
        default="omni-moderation-latest", validation_alias="MODERATION_MODEL"
    )
    ollama_uri: str = "http://localhost:11434"
    enable_json_schema: bool = Field(
        default=True, validation_alias="ENABLE_JSON_SCHEMA"
    )
    json_schema_validation: bool = Field(
        default=True, validation_alias="JSON_SCHEMA_VALIDATION"
    )
    json_compatible_models: list[str] = Field(
        default=[
            "gpt-6.2-sol",
            "gpt-6.1-terra",
            "gpt-6-luna",
            "gemini/gemini-3.1-flash-lite",
            "gemini/gemini-3.8-flash",
            "claude-haiku-5-5",
            "claude-sonnet-5-5",
        ],
        validation_alias="JSON_COMPATIBLE_MODELS",
    )
    enable_cost_tracking: bool = Field(
        default=True, validation_alias="ENABLE_COST_TRACKING"
    )
    use_litellm_model_cost_map: bool = Field(
        default=True, validation_alias="USE_LITELLM_MODEL_COST_MAP"
    )
    custom_model_cost_map_url: str | None = Field(
        default=None, validation_alias="CUSTOM_MODEL_COST_MAP_URL"
    )
    model_pricing: dict[str, dict[str, float]] = Field(default_factory=dict)


class LatexSettings(BaseSettings):
    compiler_path: str = "pdflatex"
    output_dir: Path = Path("output")
    templates_dir: Path = Path("templates/latex")
    temp_extensions: list[str] = Field(default=[".aux", ".log", ".out"])
    compiler_options: list[str] = Field(
        default_factory=lambda: ["-interaction=nonstopmode", "-no-shell-escape"]
    )
    cleanup_temp_files: bool = True
    suppress_logs: bool = True
    log_level: str = "ERROR"
    default_resume_template_id: str = "classic"
    default_cover_letter_template_id: str = "standard"

    @field_validator("output_dir", "templates_dir")
    @classmethod
    def create_directory_if_not_exists(cls, v: Path) -> Path:
        return _ensure_directory(v)

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        valid = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if v.upper() not in valid:
            raise ValueError(f"Log level must be one of {sorted(valid)}")
        return v.upper()


class LoggingSettings(BaseSettings):
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: str = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    log_file: Path | None = Path("./logs/app.log")
    log_to_console: bool = True
    log_to_file: bool = True
    log_file_max_size: int = 10 * 1024 * 1024
    log_file_backup_count: int = 5

    @field_validator("log_level", mode="before")
    @classmethod
    def uppercase_log_level(cls, v: Any) -> Any:
        return v.upper() if isinstance(v, str) else v

    @field_validator("log_file")
    @classmethod
    def create_log_directory_if_not_exists(cls, v: Path | None) -> Path | None:
        if v:
            _ensure_directory(v.parent)
        return v


class PreferenceSettings(BaseSettings):
    default_latex_templates: dict[str, str] = Field(
        default={
            "default_resume_template_id": "classic",
            "default_cover_letter_template_id": "standard",
        }
    )
    career_summary_min_words: int = Field(
        default=15, validation_alias="PREF_CAREER_SUMMARY_MIN_WORDS"
    )
    career_summary_max_words: int = Field(
        default=25, validation_alias="PREF_CAREER_SUMMARY_MAX_WORDS"
    )
    work_experience_max_jobs: int = Field(
        default=4, validation_alias="PREF_WORK_EXPERIENCE_MAX_JOBS"
    )
    work_experience_bullet_points_per_job: int = Field(
        default=3, validation_alias="PREF_WORK_EXPERIENCE_BULLET_POINTS"
    )
    project_max_projects: int = Field(
        default=4, validation_alias="PREF_PROJECT_MAX_PROJECTS"
    )
    project_bullet_points_per_project: int = Field(
        default=3, validation_alias="PREF_PROJECT_BULLET_POINTS"
    )
    cover_letter_paragraphs: int = Field(
        default=5, validation_alias="PREF_COVER_LETTER_PARAGRAPHS"
    )
    cover_letter_target_age: int = Field(
        default=25, validation_alias="PREF_COVER_LETTER_AGE_LEVEL"
    )
    skills_max_categories: int = Field(
        default=5, validation_alias="PREF_SKILLS_MAX_CATEGORIES"
    )
    skills_min_per_category: int = Field(
        default=8, validation_alias="PREF_SKILLS_MIN_PER_CATEGORY"
    )
    skills_max_per_category: int = Field(
        default=10, validation_alias="PREF_SKILLS_MAX_PER_CATEGORY"
    )
    education_max_entries: int = Field(
        default=3, validation_alias="PREF_EDUCATION_MAX_ENTRIES"
    )
    education_max_courses: int = Field(
        default=6, validation_alias="PREF_EDUCATION_MAX_COURSES"
    )
    awards_max_awards: int = Field(default=4, validation_alias="PREF_AWARDS_MAX_AWARDS")
    publications_max_publications: int = Field(
        default=3, validation_alias="PREF_PUBLICATIONS_MAX_PUBLICATIONS"
    )

    def get_prompt_variables(self) -> dict[str, Any]:
        return {
            "selection_mode": "dynamic",
            "career_summary": {
                "min_words": self.career_summary_min_words,
                "max_words": self.career_summary_max_words,
            },
            "skills": {
                "max_categories": self.skills_max_categories,
                "min_per_category": self.skills_min_per_category,
                "max_per_category": self.skills_max_per_category,
            },
            "work_experience": {
                "max_jobs": self.work_experience_max_jobs,
                "bullet_points_per_job": self.work_experience_bullet_points_per_job,
            },
            "education": {
                "max_entries": self.education_max_entries,
                "max_courses": self.education_max_courses,
            },
            "project": {
                "max_projects": self.project_max_projects,
                "bullet_points_per_project": self.project_bullet_points_per_project,
            },
            "publications": {"max_publications": self.publications_max_publications},
            "awards": {"max_awards": self.awards_max_awards},
            "cover_letter": {
                "paragraphs": self.cover_letter_paragraphs,
                "target_age": self.cover_letter_target_age,
            },
        }


class APISettings(BaseSettings):
    model_config = _settings_config(env_prefix="API_")

    cors_origins: list[str] = Field(
        default=["http://localhost:3000", "http://localhost:5173"]
    )
    cors_allow_credentials: bool = True
    cors_allow_methods: list[str] = Field(default=["*"])
    cors_allow_headers: list[str] = Field(default=["*"])
    api_prefix: str = "/api/v1"
    debug: bool = False
    docs_url: str = "/docs"
    redoc_url: str = "/redoc"
    openapi_url: str = "/openapi.json"
    title: str = "YARBA API"
    description: str = "API for building resumes and cover letters"
    version: str = "1.0.0"
    rate_limit: int = 60
    rate_limit_window: int = 60
    pdf_rate_limit: int = 3
    pdf_rate_limit_window: int = 120

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Any) -> Any:
        return _parse_str_list(v)


class ResendSettings(BaseSettings):
    model_config = _settings_config(env_prefix="RESEND__")

    api_key: SecretStr = Field(default=SecretStr(""), validation_alias="API_KEY")
    webhook_secret: SecretStr = Field(
        default=SecretStr(""), validation_alias="WEBHOOK_SECRET"
    )
    from_address: str = Field(default="noreply@yarba.app", validation_alias="FROM")
    resume_from_address: str = Field(
        default="resumes@yarba.app", validation_alias="RESUME_FROM"
    )


class EmailSettings(BaseSettings):
    model_config = _settings_config(env_prefix="EMAIL__")

    provider: Literal["resend"] = "resend"


class FeatureSettings(BaseSettings):
    model_config = _settings_config(env_prefix="FEATURE_")

    enable_email_to_resume: bool = Field(
        default=False, validation_alias="ENABLE_EMAIL_TO_RESUME"
    )
    enable_clearance_check: bool = Field(
        default=True, validation_alias="ENABLE_CLEARANCE_CHECK"
    )
    restriction_keywords: list[str] = Field(
        default=[
            "security clearance",
            "clearance required",
            "active clearance",
            "maintain clearance",
            "obtain clearance",
            "clearance eligible",
            "top secret clearance",
            "secret clearance",
            "confidential clearance",
            "public trust clearance",
            "ts/sci clearance",
            "polygraph required",
            "background investigation",
            "q clearance",
            "l clearance",
            "nato secret",
            "cosmic top secret",
            "us citizen required",
            "u.s. citizen required",
            "us citizenship required",
            "u.s. citizenship required",
            "must be us citizen",
            "must be u.s. citizen",
            "citizen of the united states",
            "american citizen required",
            "born in the usa",
            "naturalized citizen",
        ],
        validation_alias="RESTRICTION_KEYWORDS",
    )

    @field_validator("restriction_keywords", mode="before")
    @classmethod
    def parse_keyword_lists(cls, v: Any) -> Any:
        return _parse_str_list(v)


_STORAGE_ALIAS_FIELDS = (
    ("AWS_ACCESS_KEY", "aws_access_key"),
    ("AWS_SECRET_KEY", "aws_secret_key"),
    ("AWS_REGION", "aws_region"),
    ("AWS_BUCKET", "aws_bucket"),
    ("AWS_USE_PRESIGNED_URLS", "aws_use_presigned_urls"),
    ("AWS_PRESIGNED_URL_EXPIRY", "aws_presigned_url_expiry"),
    ("CLOUDFRONT_ENABLED", "cloudfront_enabled"),
    ("CLOUDFRONT_DISTRIBUTION_ID", "cloudfront_distribution_id"),
    ("CLOUDFRONT_DOMAIN", "cloudfront_domain"),
    ("CLOUDFRONT_KEY_PAIR_ID", "cloudfront_key_pair_id"),
    ("CLOUDFRONT_PRIVATE_KEY_PATH", "cloudfront_private_key_path"),
    ("CLOUDFRONT_URL_EXPIRY", "cloudfront_url_expiry"),
)


class StorageSettings(BaseSettings):
    model_config = _settings_config(env_prefix="STORAGE_")

    @model_validator(mode="before")
    @classmethod
    def _coalesce_storage_env_aliases(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        for base_env, field_name in _STORAGE_ALIAS_FIELDS:
            if field_name in data:
                continue
            for prefix in ("", "STORAGE_", "STORAGE__"):
                env_key = f"{prefix}{base_env}"
                if env_key in data:
                    data[field_name] = data[env_key]
                    break
        return data

    provider: str = "aws_s3"
    aws_access_key: str | None = None
    aws_secret_key: str | None = None
    aws_region: str | None = "us-east-1"
    aws_bucket: str = "yarba-local"
    aws_use_presigned_urls: bool = False
    aws_presigned_url_expiry: int = 3600
    cloudfront_enabled: bool = False
    cloudfront_distribution_id: str | None = None
    cloudfront_domain: str | None = None
    cloudfront_key_pair_id: str | None = None
    cloudfront_private_key_path: Path | None = None
    cloudfront_url_expiry: int = 86400
    local_storage_path: str = "uploads"
    profile_pictures_path: str = "profile_pictures"
    signatures_path: str = Field(
        default="signatures", validation_alias="SIGNATURES_PATH"
    )
    resumes_path: str = Field(default="resumes", validation_alias="RESUMES_PATH")
    cover_letters_path: str = Field(
        default="cover-letters", validation_alias="COVER_LETTERS_PATH"
    )
    max_image_size: int = Field(
        default=5 * 1024 * 1024, validation_alias="MAX_IMAGE_SIZE"
    )
    max_pdf_size: int = Field(default=10 * 1024 * 1024, validation_alias="MAX_PDF_SIZE")
    allowed_image_types: list[str] = Field(
        default=["image/jpeg", "image/png", "image/gif", "image/webp"],
        validation_alias="ALLOWED_IMAGE_TYPES",
    )
    aws_acm_certificate_arn: str | None = None

    @field_validator("local_storage_path")
    @classmethod
    def create_directory_if_not_exists(cls, v: str) -> Path:
        return _ensure_directory(Path(v))


class PathSettings(BaseSettings):
    base_dir: Path = Path().absolute()
    temp_dir: Path = Path("temp")
    prompts_dir: Path = Path("prompts")
    output_dir: Path = Path("output")

    @field_validator("temp_dir", "prompts_dir", "output_dir")
    @classmethod
    def create_directory_if_not_exists(cls, v: Path) -> Path:
        return _ensure_directory(v)


_ENV_ALIASES = {
    "dev": "local",
    "development": "local",
    "local": "local",
    "stage": "staging",
    "staging": "staging",
    "prod": "production",
    "production": "production",
    "test": "test",
    "testing": "test",
}


class IntegrationSettings(BaseSettings):
    """Optional third-party integration credentials (GitHub, ElevenLabs)."""

    model_config = _settings_config()

    github_token: SecretStr | None = Field(
        default=None,
        validation_alias="GITHUB_TOKEN",
    )
    elevenlabs_api_key: SecretStr | None = Field(
        default=None,
        validation_alias="ELEVENLABS_API_KEY",
    )
    elevenlabs_model_id: str = Field(
        default="eleven_turbo_v2_5",
        validation_alias="ELEVENLABS_MODEL_ID",
    )


class Settings(BaseSettings):
    model_config = _settings_config(extra_nested=True)

    app_env: Literal["local", "staging", "production", "test"] = "local"
    env: str = "development"
    debug: bool = False
    app_name: str = "YARBA"
    version: str = "0.1.0"
    frontend_url: str = Field(
        default="http://localhost:3000", validation_alias="FRONTEND_URL"
    )

    @model_validator(mode="before")
    @classmethod
    def _normalize_app_env(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        raw = (
            data.get("app_env")
            or os.environ.get("APP_ENV")
            or os.environ.get("ENVIRONMENT")
            or data.get("env")
        )
        if raw is not None:
            norm = str(raw).strip().lower()
            data["app_env"] = _ENV_ALIASES.get(norm, norm)
        return data

    @model_validator(mode="after")
    def _sync_legacy_env(self) -> Self:
        if self.app_env in {"production", "staging", "test"}:
            self.env = self.app_env
        return self

    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    auth: AuthSettings = Field(default_factory=AuthSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    latex: LatexSettings = Field(default_factory=LatexSettings)
    integrations: IntegrationSettings = Field(default_factory=IntegrationSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)
    preferences: PreferenceSettings = Field(default_factory=PreferenceSettings)
    api: APISettings = Field(default_factory=APISettings)
    paths: PathSettings = Field(default_factory=PathSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    features: FeatureSettings = Field(default_factory=FeatureSettings)
    email: EmailSettings = Field(default_factory=EmailSettings)
    resend: ResendSettings = Field(default_factory=ResendSettings)

    @property
    def mongodb_uri(self) -> str:
        return self.database.url

    @property
    def mongodb_database(self) -> str:
        return self.database.name

    @property
    def jwt_secret_key(self) -> SecretStr:
        return self.auth.jwt_secret_key

    @property
    def jwt_algorithm(self) -> str:
        return self.auth.jwt_algorithm

    @property
    def jwt_access_token_expire_minutes(self) -> int:
        return self.auth.jwt_access_token_expire_minutes

    @property
    def cors_origins(self) -> list[str]:
        return self.api.cors_origins

    @property
    def environment(self) -> str:
        return self.app_env

    @property
    def public_api_base_url(self) -> str:
        return self.auth.api_base_url.rstrip("/")

    def assert_safe_environment(self) -> None:
        allow_prod = os.getenv("ALLOW_PROD_ACCESS") == "1"
        if self.app_env != "production" and not allow_prod:
            reasons: list[str] = []
            if self.database.name.strip().lower() == "rbt":
                reasons.append("database.name is 'rbt'")
            db_url = self.database.url.strip().lower()
            if db_url.startswith("mongodb+srv://") or _url_matches_domain(
                db_url, "mongodb.net"
            ):
                reasons.append("database.url targets Atlas")
            if _url_matches_domain(self.public_api_base_url, "yarba.app"):
                reasons.append("public_api_base_url targets yarba.app")
            if _url_matches_domain(self.frontend_url, "yarba.app"):
                reasons.append("frontend_url targets yarba.app")
            if reasons:
                raise RuntimeError(
                    f"Refusing prod access in app_env={self.app_env!r}: "
                    + ", ".join(reasons)
                    + ". Set ALLOW_PROD_ACCESS=1 to override."
                )

        if self.app_env == "production":
            if self.auth.jwt_secret_key.get_secret_value() == "your-secret-key":
                raise RuntimeError(
                    "Refusing to start in production with default jwt_secret_key"
                )
            if self.debug or self.api.debug:
                raise RuntimeError("Refusing to start in production with debug=True")


settings = Settings()


def assert_safe_environment() -> None:
    settings.assert_safe_environment()


def get_settings() -> Settings:
    return settings
