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
        # Real Atlas / yarba.app hosts
        ("mongodb://cluster0.abc.mongodb.net/yarba", "mongodb.net", True),
        (
            "mongodb://user:pass@cluster0.abc.mongodb.net:27017/yarba",
            "mongodb.net",
            True,
        ),
        (
            "mongodb://localhost:27017,cluster0.abc.mongodb.net:27017/yarba",
            "mongodb.net",
            True,
        ),
        ("mongodb+srv://CLUSTER0.ABC.MONGODB.NET./yarba", "mongodb.net", True),
        ("mongodb://mongodb.net/yarba", "mongodb.net", True),
        ("https://yarba.app", "yarba.app", True),
        ("https://api.yarba.app/v1", "yarba.app", True),
        ("https://app.yarba.app:8443/login", "yarba.app", True),
        ("yarba.app", "yarba.app", True),
        # False-positive substrings in query, path, userinfo, or lookalike hosts
        ("mongodb://evil.com/?q=.mongodb.net", "mongodb.net", False),
        ("mongodb://user.mongodb.net:pass@localhost:27017/db", "mongodb.net", False),
        ("mongodb://fake-mongodb.net/db", "mongodb.net", False),
        ("mongodb://mongodb.net.evil.com/db", "mongodb.net", False),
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
        "mongodb://evil.com/?q=.mongodb.net",
        "mongodb://user.mongodb.net:pass@localhost:27017/local_db",
        "mongodb://fake-mongodb.net:27017/local_db",
        "mongodb://mongodb.net.evil.com:27017/local_db",
    ],
)
def test_assert_safe_environment_allows_non_atlas_false_positives(
    monkeypatch: pytest.MonkeyPatch, db_url: str
) -> None:
    monkeypatch.delenv("ALLOW_PROD_ACCESS", raising=False)
    safe = Settings(
        _env_file=None,
        app_env="local",
        database=DatabaseSettings(_env_file=None, url=db_url, name="local_db"),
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
            "mongodb://user:pass@localhost:27017,cluster0.abc.mongodb.net:27017/dev",
            "http://localhost:8000",
            "http://localhost:3000",
            "Atlas",
        ),
        (
            "mongodb://localhost:27017",
            "https://api.yarba.app",
            "http://localhost:3000",
            "public_api_base_url targets yarba.app",
        ),
        (
            "mongodb://localhost:27017",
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
        database=DatabaseSettings(_env_file=None, url=db_url, name="staging_db"),
        auth=AuthSettings(_env_file=None, api_base_url=api_base_url),
        frontend_url=frontend_url,
    )
    with pytest.raises(RuntimeError, match=expected_match):
        unsafe.assert_safe_environment()
