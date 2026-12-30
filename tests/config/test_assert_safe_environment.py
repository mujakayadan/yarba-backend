"""Tests for host matching in environment safety checks."""

import pytest

from config.settings import (
    AuthSettings,
    DatabaseSettings,
    Settings,
    _url_matches_domain,
)


@pytest.mark.parametrize(
    ("url", "domain", "expected"),
    [
        # Real Neon / yarba.app hosts
        ("postgresql://cluster0.abc.neon.tech/yarba", "neon.tech", True),
        (
            "postgresql://user:pass@cluster0.abc.neon.tech:5432/yarba",
            "neon.tech",
            True,
        ),
        (
            "postgresql://localhost:5432,cluster0.abc.neon.tech:5432/yarba",
            "neon.tech",
            True,
        ),
        ("postgresql://CLUSTER0.ABC.NEON.TECH./yarba", "neon.tech", True),
        ("postgresql://neon.tech/yarba", "neon.tech", True),
        ("https://yarba.app", "yarba.app", True),
        ("https://api.yarba.app/v1", "yarba.app", True),
        ("https://app.yarba.app:8443/login", "yarba.app", True),
        ("yarba.app", "yarba.app", True),
        # False-positive substrings in query, path, userinfo, or lookalike hosts
        ("postgresql://evil.com/?q=.neon.tech", "neon.tech", False),
        ("postgresql://user.neon.tech:pass@localhost:5432/db", "neon.tech", False),
        ("postgresql://fake-neon.tech/db", "neon.tech", False),
        ("postgresql://neon.tech.evil.com/db", "neon.tech", False),
        ("https://evil.com/?q=yarba.app", "yarba.app", False),
        ("https://evil.com/yarba.app", "yarba.app", False),
        ("https://notyarba.app", "yarba.app", False),
        ("https://yarba.app.evil.com", "yarba.app", False),
        ("http://[::1]:8000", "yarba.app", False),
        ("http://[::1", "yarba.app", False),
        ("", "yarba.app", False),
    ],
)
def test_url_matches_domain(url: str, domain: str, expected: bool) -> None:
    assert _url_matches_domain(url, domain) is expected


@pytest.mark.parametrize(
    "db_url",
    [
        "postgresql://evil.com/?q=.neon.tech",
        "postgresql://user.neon.tech:pass@localhost:5432/local_db",
        "postgresql://fake-neon.tech:5432/local_db",
        "postgresql://neon.tech.evil.com:5432/local_db",
    ],
)
def test_assert_safe_environment_allows_non_neon_false_positives(
    monkeypatch: pytest.MonkeyPatch, db_url: str
) -> None:
    monkeypatch.delenv("ALLOW_PROD_ACCESS", raising=False)
    safe = Settings(
        _env_file=None,
        app_env="local",
        database=DatabaseSettings(_env_file=None, url=db_url),
        auth=AuthSettings(
            _env_file=None, api_base_url="https://evil.com/?next=https://yarba.app"
        ),
        frontend_url="https://notyarba.app/yarba.app",
    )
    safe.assert_safe_environment()


@pytest.mark.parametrize(
    ("db_url", "api_base_url", "frontend_url", "expected_match"),
    [
        (
            "postgresql://user:pass@localhost:5432,cluster0.abc.neon.tech:5432/dev",
            "http://localhost:8000",
            "http://localhost:3000",
            "Neon",
        ),
        (
            "postgresql://localhost:5432",
            "https://api.yarba.app",
            "http://localhost:3000",
            "public_api_base_url targets yarba.app",
        ),
        (
            "postgresql://localhost:5432",
            "http://localhost:8000",
            "https://yarba.app",
            "frontend_url targets yarba.app",
        ),
    ],
)
def test_assert_safe_environment_blocks_real_prod_hosts(
    monkeypatch: pytest.MonkeyPatch,
    db_url: str,
    api_base_url: str,
    frontend_url: str,
    expected_match: str,
) -> None:
    monkeypatch.delenv("ALLOW_PROD_ACCESS", raising=False)
    unsafe = Settings(
        _env_file=None,
        app_env="staging",
        database=DatabaseSettings(_env_file=None, url=db_url),
        auth=AuthSettings(_env_file=None, api_base_url=api_base_url),
        frontend_url=frontend_url,
    )
    with pytest.raises(RuntimeError, match=expected_match):
        unsafe.assert_safe_environment()
