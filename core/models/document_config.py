"""Shared Pydantic configuration for document models."""

from pydantic import ConfigDict

DOCUMENT_MODEL_CONFIG = ConfigDict(
    validate_assignment=True,
    arbitrary_types_allowed=True,
)

NESTED_MODEL_CONFIG = ConfigDict(validate_assignment=True)
