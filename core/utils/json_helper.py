"""Utilities for handling JSON serialization."""

import logging
from datetime import datetime
from typing import Any

from beanie import PydanticObjectId
from bson import ObjectId

logger = logging.getLogger(__name__)


def convert_to_serializable(data: Any) -> Any:
    """Convert data to a JSON serializable format.

    Args:
        data: The data to convert (any type)

    Returns:
        The data in a serializable format
    """
    try:
        if data is None:
            return None
        elif isinstance(data, PydanticObjectId | ObjectId):
            return str(data)
        elif isinstance(data, datetime):
            return data.isoformat()
        elif hasattr(data, "model_dump"):
            return data.model_dump()
        elif isinstance(data, list | dict):
            if isinstance(data, list):
                return [convert_to_serializable(item) for item in data]
            return {key: convert_to_serializable(value) for key, value in data.items()}
        elif isinstance(data, str | int | float | bool):
            return data
        else:
            return str(data)
    except Exception as e:
        logger.error(
            f"Error converting {type(data).__name__} to serializable format: {e}"
        )
        return str(data)
