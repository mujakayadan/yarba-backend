"""Shared request validation helpers for API routers."""

from __future__ import annotations

from io import BytesIO

from beanie import PydanticObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, UploadFile, status
from PIL import Image

IMAGE_MAGIC: tuple[bytes, ...] = (
    b"\xff\xd8\xff",
    b"\x89PNG\r\n\x1a\n",
    b"GIF87a",
    b"GIF89a",
    b"RIFF",
)
PDF_MAGIC: tuple[bytes, ...] = (b"%PDF-",)
DOCX_MAGIC: tuple[bytes, ...] = (b"PK\x03\x04",)


def parse_object_id(value: str, label: str = "ID") -> PydanticObjectId:
    """Parse a MongoDB ObjectId string or raise HTTP 400."""
    try:
        return PydanticObjectId(value)
    except (InvalidId, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid {label} format",
        ) from exc


async def validate_upload(
    file: UploadFile,
    max_bytes: int,
    allowed_magic: tuple[bytes, ...] | dict[str, tuple[bytes, ...]],
    *,
    allowed_content_types: set[str] | None = None,
    verify_image: bool = False,
) -> bytes:
    """Validate uploaded file content type, byte length, and magic header."""
    if isinstance(allowed_magic, dict):
        content_type = file.content_type or ""
        if content_type not in allowed_magic:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported file type: {file.content_type}",
            )
        expected_magic = allowed_magic[content_type]
    else:
        if allowed_content_types and file.content_type not in allowed_content_types:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported file type: {file.content_type}",
            )
        expected_magic = allowed_magic

    content = await file.read(max_bytes + 1)
    await file.seek(0)

    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )
    if len(content) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File too large. Maximum size is {max_bytes} bytes.",
        )

    if not any(content.startswith(magic) for magic in expected_magic):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file content signature",
        )
    if (
        content.startswith(b"RIFF")
        and b"RIFF" in expected_magic
        and content[8:12] != b"WEBP"
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid WebP image signature",
        )

    if verify_image:
        try:
            with Image.open(BytesIO(content)) as img:
                img.verify()
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid image file",
            ) from exc

    return content
