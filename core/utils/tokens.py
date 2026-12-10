"""Unified token generation and one-way SHA-256 hashing utilities."""

import hashlib
import secrets

AGENT_TOKEN_PREFIX = "yarba_pat_"
AUTH_ACTION_TOKEN_PREFIX = "yarba_action_"
PORTFOLIO_SITE_TOKEN_PREFIX = "pst_"
REFRESH_TOKEN_PREFIX = "yarba_rt_"


def generate_token(prefix: str = "", nbytes: int = 32) -> str:
    """Generate a cryptographically random opaque token with an optional prefix."""
    return f"{prefix}{secrets.token_urlsafe(nbytes)}"


def hash_token(raw_token: str) -> str:
    """Return the deterministic SHA-256 hex digest for token storage and lookup."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
