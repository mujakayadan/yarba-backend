"""Regression tests for DigitalOcean production environment settings."""

import pytest

from config.settings import Settings

_DO_PRODUCTION_ENV: dict[str, str] = {
    "PORT": "8000",
    "HOST": "0.0.0.0",
    "LOG_LEVEL": "INFO",
    "WORKERS": "2",
    "MONGODB_URI": "mongodb+srv://cluster0.example.mongodb.net",
    "MONGODB_DATABASE": "rbt",
    "API_CORS_ORIGINS": '["https://yarba.app"]',
    "JWT_SECRET_KEY": "x" * 40,
    "JWT_ALGORITHM": "HS256",
    "JWT_ACCESS_TOKEN_EXPIRE_MINUTES": "1440",
    "PASSWORD_RESET_TOKEN_EXPIRE_HOURS": "24",
    "VERIFICATION_TOKEN_EXPIRE_HOURS": "24",
    "MAX_LOGIN_ATTEMPTS": "5",
    "ACCOUNT_LOCKOUT_MINUTES": "15",
    "FIREBASE_PROJECT_ID": "dummy-firebase-project",
    "FIREBASE_PRIVATE_KEY_BASE64": "ZHVtbXk=",
    "FIREBASE_CLIENT_EMAIL": "dummy@example.iam.gserviceaccount.com",
    "FIREBASE_CLIENT_ID": "1234567890",
    "FIREBASE_CLIENT_CERT_URL": "https://example.com/cert",
    "FIREBASE_API_KEY": "dummy-firebase-api-key",
    "STORAGE_CLOUDFRONT_ENABLED": "true",
    "STORAGE_CLOUDFRONT_DOMAIN": "cdn.yarba.app",
    "STORAGE_PROVIDER": "aws_s3",
    "STORAGE_AWS_BUCKET": "dummy-bucket",
    "STORAGE_AWS_REGION": "us-east-1",
    "STORAGE_AWS_ACCESS_KEY": "dummy-access-key",
    "STORAGE_AWS_SECRET_KEY": "dummy-secret-key",
    "ANTHROPIC_API_KEY": "dummy-anthropic-key",
    "OPENAI_API_KEY": "dummy-openai-key",
    "STORAGE_AWS_ACM_CERTIFICATE_ARN": (
        "arn:aws:acm:us-east-1:123456789012:certificate/dummy"
    ),
    "STORAGE_CLOUDFRONT_DISTRIBUTION_ID": "EDUMMY123456",
    "VERCEL_AUTH_TOKEN": "dummy-vercel-token",
    "VERCEL_DOMAIN_NAME": "yarba.app",
    "FEATURES__ENABLE_EMAIL_TO_RESUME": "true",
    "RESEND__API_KEY": "dummy-resend-key",
    "RESEND__WEBHOOK_SECRET": "dummy-resend-webhook-secret",
    "RESEND__FROM": "noreply@yarba.app",
    "FRONTEND_URL": "https://yarba.app",
    "APPLICATION_DATA_ENCRYPTION_KEY": "dummy-encryption-key",
    "API_BASE_URL": "https://api.yarba.app",
    "RESEND__RESUME_FROM": "resumes@yarba.app",
    "FEATURES__ENABLE_FIREBASE_AUTH": "false",
    "FEATURES__ENABLE_NATIVE_AUTH": "true",
    "OAUTH_GOOGLE_WEB_AUDIENCES": "dummy-client-id.apps.googleusercontent.com",
}


def _configure_do_env(monkeypatch: pytest.MonkeyPatch, *, app_env: str | None) -> None:
    for var in ("ENVIRONMENT", "APP_ENV", "ALLOW_PROD_ACCESS", "DEBUG", "API_DEBUG"):
        monkeypatch.delenv(var, raising=False)
    for key, value in _DO_PRODUCTION_ENV.items():
        monkeypatch.setenv(key, value)
    if app_env is not None:
        monkeypatch.setenv("APP_ENV", app_env)


def test_do_production_env_constructs_and_passes_safety_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_do_env(monkeypatch, app_env="production")

    prod_settings = Settings()

    assert prod_settings.app_env == "production"
    assert prod_settings.features.enable_email_to_resume is True
    assert prod_settings.storage.cloudfront_enabled is True
    assert prod_settings.public_api_base_url == "https://api.yarba.app"
    assert prod_settings.frontend_url == "https://yarba.app"
    prod_settings.assert_safe_environment()


def test_do_production_env_without_app_env_raises_runtime_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure_do_env(monkeypatch, app_env=None)

    untagged_settings = Settings()

    assert untagged_settings.app_env == "local"
    with pytest.raises(RuntimeError, match="Refusing prod access"):
        untagged_settings.assert_safe_environment()
