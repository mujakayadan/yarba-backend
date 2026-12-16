"""Storage providers for local filesystem and AWS S3 / CloudFront."""

import asyncio
import os
import time
import uuid
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import boto3
from botocore.exceptions import ClientError
from botocore.signers import CloudFrontSigner
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import HTTPException, UploadFile, status
from PIL import Image

from config.logging_config import get_logger
from config.settings import settings

logger = get_logger(__name__)


class StorageProvider:
    """Base interface and validation helpers for storage backends."""

    async def validate_image(self, file: UploadFile) -> tuple[bool, str]:
        if file.content_type not in settings.storage.allowed_image_types:
            return (
                False,
                f"Unsupported file type: {file.content_type}. Allowed types: {', '.join(settings.storage.allowed_image_types)}",
            )
        content = await file.read()
        await file.seek(0)
        if len(content) > settings.storage.max_image_size:
            return (
                False,
                f"File too large. Maximum size: {settings.storage.max_image_size / 1024 / 1024}MB",
            )
        try:
            Image.open(BytesIO(content)).verify()
            return True, ""
        except Exception as e:
            logger.error("Invalid image file: %s", e)
            return False, "Invalid image file"

    async def validate_pdf(self, content: bytes) -> tuple[bool, str]:
        if len(content) > settings.storage.max_pdf_size:
            return (
                False,
                f"PDF too large. Maximum size: {settings.storage.max_pdf_size / 1024 / 1024}MB",
            )
        if not content.startswith(b"%PDF-"):
            return False, "Not a valid PDF file (missing PDF header)"
        return True, ""

    async def _save_object(
        self,
        subdir: str,
        owner_id: str,
        data: bytes,
        ext: str,
        content_type: str,
    ) -> str:
        raise NotImplementedError

    async def save_profile_picture(self, file: UploadFile, user_id: str) -> str:
        is_valid, error_message = await self.validate_image(file)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=error_message
            )
        ext = os.path.splitext(file.filename or "profile")[1].lower() or ".jpg"
        content = await file.read()
        return await self._save_object(
            settings.storage.profile_pictures_path,
            user_id,
            content,
            ext,
            file.content_type or "image/jpeg",
        )

    async def save_signature(self, signature_data: bytes, user_id: str) -> str:
        return await self._save_object(
            settings.storage.signatures_path,
            user_id,
            signature_data,
            ".png",
            "image/png",
        )

    async def save_resume_pdf(self, pdf_data: bytes, resume_id: str) -> str:
        return await self._save_pdf(settings.storage.resumes_path, resume_id, pdf_data)

    async def save_cover_letter_pdf(self, pdf_data: bytes, cover_letter_id: str) -> str:
        return await self._save_pdf(
            settings.storage.cover_letters_path, cover_letter_id, pdf_data
        )

    async def _save_pdf(self, subdir: str, resource_id: str, pdf_data: bytes) -> str:
        is_valid, error_message = await self.validate_pdf(pdf_data)
        if not is_valid:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=error_message
            )
        return await self._save_object(
            subdir, resource_id, pdf_data, ".pdf", "application/pdf"
        )

    async def save_account_export(self, archive: bytes, request_id: str) -> str:
        return await self._save_object(
            "account-exports", request_id, archive, ".zip", "application/zip"
        )

    async def delete_file(self, object_key: str) -> bool:
        raise NotImplementedError

    def get_url(self, object_key: str | None) -> str | None:
        raise NotImplementedError

    async def get_file(self, object_key: str) -> bytes:
        raise NotImplementedError


class LocalStorageProvider(StorageProvider):
    """Provider for local filesystem storage."""

    def _resolve_safe_path(self, object_key: str) -> Path:
        base_dir = (
            settings.paths.base_dir / settings.storage.local_storage_path
        ).resolve()
        target = (base_dir / object_key).resolve()
        if not target.is_relative_to(base_dir) or target == base_dir:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid storage object key",
            )
        return target

    async def _save_object(
        self,
        subdir: str,
        owner_id: str,
        data: bytes,
        ext: str,
        content_type: str,
    ) -> str:
        _ = content_type
        storage_dir = (
            settings.paths.base_dir / settings.storage.local_storage_path / subdir
        )
        os.makedirs(storage_dir, exist_ok=True)
        filename = f"{owner_id}-{uuid.uuid4()}{ext}"
        (storage_dir / filename).write_bytes(data)
        return f"{subdir}/{filename}"

    async def delete_file(self, object_key: str) -> bool:
        if not object_key:
            return False
        try:
            file_path = self._resolve_safe_path(object_key)
            if file_path.is_file():
                file_path.unlink()
                return True
            return False
        except HTTPException:
            return False
        except Exception as e:
            logger.error("Error deleting file %s: %s", object_key, e)
            return False

    def get_url(self, object_key: str | None) -> str | None:
        if not object_key or "/" not in object_key:
            return None
        return f"{settings.public_api_base_url}/static/{object_key}"

    async def get_file(self, object_key: str) -> bytes:
        file_path = self._resolve_safe_path(object_key)
        if not file_path.is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="File not found in storage",
            )
        return file_path.read_bytes()


class AWSS3StorageProvider(StorageProvider):
    """Provider for AWS S3 and CloudFront storage."""

    def __init__(self) -> None:
        session = boto3.session.Session(
            aws_access_key_id=settings.storage.aws_access_key,
            aws_secret_access_key=settings.storage.aws_secret_key,
            region_name=settings.storage.aws_region,
        )
        self.s3_client = session.client("s3")
        self.bucket = settings.storage.aws_bucket
        self.cloudfront_enabled = settings.storage.cloudfront_enabled
        self.cloudfront_domain = settings.storage.cloudfront_domain
        self.cloudfront_signer: CloudFrontSigner | None = None

        key_path = settings.storage.cloudfront_private_key_path
        if (
            self.cloudfront_enabled
            and self.cloudfront_domain
            and settings.storage.cloudfront_key_pair_id
            and key_path
            and os.path.exists(key_path)
        ):
            try:
                with open(key_path, "rb") as key_file:
                    private_key = serialization.load_pem_private_key(
                        key_file.read(), password=None, backend=default_backend()
                    )
                if not isinstance(private_key, rsa.RSAPrivateKey):
                    raise TypeError("CloudFront private key must be an RSA private key")
                self.cloudfront_signer = CloudFrontSigner(
                    settings.storage.cloudfront_key_pair_id,
                    lambda msg: private_key.sign(
                        msg, padding.PKCS1v15(), hashes.SHA1()
                    ),
                )
            except Exception as e:
                logger.error("Failed to initialize CloudFront signer: %s", e)

    async def _save_object(
        self,
        subdir: str,
        owner_id: str,
        data: bytes,
        ext: str,
        content_type: str,
    ) -> str:
        object_key = f"{subdir}/{owner_id}-{uuid.uuid4()}{ext}"
        extra_kwargs: dict[str, Any] = {}
        if subdir == "account-exports":
            extra_kwargs["ServerSideEncryption"] = "AES256"
        try:
            await asyncio.to_thread(
                self.s3_client.put_object,
                Bucket=self.bucket,
                Key=object_key,
                Body=data,
                ContentType=content_type,
                **extra_kwargs,
            )
            return object_key
        except Exception as e:
            logger.error("Error uploading %s to S3: %s", object_key, e)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to upload file. Please try again.",
            ) from e

    async def delete_file(self, object_key: str) -> bool:
        if not object_key:
            return False
        try:
            await asyncio.to_thread(
                self.s3_client.delete_object, Bucket=self.bucket, Key=object_key
            )
            return True
        except Exception as e:
            logger.error("Error deleting from AWS S3: %s", e)
            return False

    def get_url(self, object_key: str | None) -> str | None:
        if not object_key:
            return None
        if self.cloudfront_enabled and self.cloudfront_domain:
            cloudfront_url = f"https://{self.cloudfront_domain}/{object_key}"
            if self.cloudfront_signer and settings.storage.cloudfront_key_pair_id:
                expiry_time = int(time.time() + settings.storage.cloudfront_url_expiry)
                try:
                    return str(
                        self.cloudfront_signer.generate_presigned_url(
                            cloudfront_url, date_less_than=expiry_time
                        )
                    )
                except Exception as e:
                    logger.error("Failed to generate CloudFront signed URL: %s", e)
            return cloudfront_url

        if settings.storage.aws_use_presigned_urls:
            try:
                return str(
                    self.s3_client.generate_presigned_url(
                        "get_object",
                        Params={"Bucket": self.bucket, "Key": object_key},
                        ExpiresIn=settings.storage.aws_presigned_url_expiry,
                    )
                )
            except Exception as e:
                logger.error("Error generating pre-signed URL: %s", e)

        return f"https://{self.bucket}.s3.{settings.storage.aws_region}.amazonaws.com/{object_key}"

    async def get_file(self, object_key: str) -> bytes:
        try:

            def _read_object() -> bytes:
                response = self.s3_client.get_object(Bucket=self.bucket, Key=object_key)
                return cast(bytes, response["Body"].read())

            return await asyncio.to_thread(_read_object)
        except ClientError as e:
            error_code = e.response.get("Error", {}).get("Code")
            if error_code in {"404", "NoSuchKey"}:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="File not found in storage",
                ) from e
            logger.error("Error reading from AWS S3: %s", e)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to read file from storage",
            ) from e


_cached_storage_provider: tuple[tuple[Any, ...], StorageProvider] | None = None


def get_storage_provider() -> StorageProvider:
    """Get a cached storage provider matching the current storage settings."""
    global _cached_storage_provider

    provider_type = settings.storage.provider.lower()
    cache_key = (
        provider_type,
        settings.storage.aws_access_key,
        settings.storage.aws_secret_key,
        settings.storage.aws_bucket,
        settings.storage.aws_region,
        settings.storage.cloudfront_enabled,
        settings.storage.cloudfront_domain,
        str(settings.storage.local_storage_path),
    )

    if (
        _cached_storage_provider is not None
        and _cached_storage_provider[0] == cache_key
    ):
        return _cached_storage_provider[1]

    if (
        provider_type == "aws_s3"
        and settings.storage.aws_access_key
        and settings.storage.aws_secret_key
    ):
        provider: StorageProvider = AWSS3StorageProvider()
    else:
        if provider_type == "aws_s3":
            logger.warning(
                "AWS S3 credentials not configured. Falling back to local storage."
            )
        provider = LocalStorageProvider()

    _cached_storage_provider = (cache_key, provider)
    return provider
