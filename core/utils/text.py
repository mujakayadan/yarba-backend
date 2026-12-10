"""Text processing utilities."""

import re


def sanitize_mongodb_uri(uri: str) -> str:
    """Sanitize a MongoDB URI by masking embedded credentials."""
    if not uri:
        return ""
    return re.sub(r"(mongodb(\+srv)?://)[^:]+:[^@]+@", r"\1***:***@", uri)
