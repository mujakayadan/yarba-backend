"""Helpers for narrowing record identifiers."""

from core.database.record import RecordId

ObjectIdLike = str | RecordId


def coerce_object_id(value: ObjectIdLike) -> RecordId:
    """Convert supported ID values to ``RecordId``."""
    if isinstance(value, RecordId):
        return value
    return RecordId(value)


def require_object_id(value: ObjectIdLike | None) -> RecordId:
    """Return a non-optional ObjectId for a persisted document."""
    if value is None:
        msg = "Expected persisted document to have an id"
        raise ValueError(msg)
    return coerce_object_id(value)
