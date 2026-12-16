"""Shared PDF response and storage cleanup helpers for resume/cover-letter routers."""

import asyncio
from collections.abc import Awaitable
from typing import Any

from fastapi import HTTPException, status
from fastapi.responses import Response

from config.logging_config import get_logger

logger = get_logger(__name__)


def pdf_download_response(pdf_bytes: bytes, filename: str) -> Response:
    """Build a standard attachment Response for PDF bytes."""
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


async def compile_pdf_with_timeout(
    compile_coro: Awaitable[bytes], timeout_seconds: int, resource_label: str
) -> bytes:
    """Await a PDF compilation coroutine with consistent HTTP error mapping."""
    try:
        pdf_bytes = await asyncio.wait_for(compile_coro, timeout=timeout_seconds)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_408_REQUEST_TIMEOUT,
            detail=f"PDF generation timed out for {resource_label}. Please try again later.",
        ) from exc
    except ValueError as exc:
        logger.error("Failed to compile PDF for %s: %s", resource_label, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to compile PDF. Please try again.",
        ) from exc

    if not pdf_bytes:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="PDF generation failed - no content returned",
        )
    return pdf_bytes


async def delete_stored_file_quietly(storage_provider: Any, key: str | None) -> None:
    """Delete an existing file key from storage without failing the caller on storage errors."""
    if not key:
        return
    try:
        deleted = await storage_provider.delete_file(key)
        if deleted:
            logger.info(f"Deleted PDF from S3: {key}")
        else:
            logger.warning(f"Failed to delete PDF from S3: {key}")
    except Exception as exc:
        logger.error(f"Error deleting file {key}: {exc}")
