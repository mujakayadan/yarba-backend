"""Consolidated FastAPI dependencies, upload validation, and service factories."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Annotated

from beanie import Document, PydanticObjectId
from bson.errors import InvalidId
from fastapi import Depends, HTTPException, UploadFile, status
from PIL import Image

from api.middleware.auth import (
    CurrentActiveUser,
    CurrentSuperuser,
    CurrentUser,
    get_current_active_user,
    get_current_user,
    require_scopes,
)
from config.settings import settings
from core.auth.oauth import AiohttpJwksFetcher, JwksCache, OAuthIdTokenVerifier
from core.job_extractor.extract_job import JobExtractor
from core.models.profile import Profile
from core.models.user import AuthenticatedUser
from core.services.account_data_service import AccountDataService
from core.services.application_profile_service import ApplicationProfileService
from core.services.auth_service import AuthService
from core.services.aws_deployment_service import AWSDeploymentService
from core.services.cover_letter_generation_service import CoverLetterGenerationService
from core.services.cover_letter_service import CoverLetterService
from core.services.document_parser_service import DocumentParserService
from core.services.email_clients.resend_client import ResendClient
from core.services.email_resume_service import (
    EmailResumeService,
    build_email_resume_service,
)
from core.services.github_repo_context_service import GitHubRepoContextService
from core.services.job_application_service import JobApplicationService
from core.services.job_service import JobService
from core.services.latex_service import LatexService
from core.services.legal_service import LegalService
from core.services.llm_service import LLMService
from core.services.moderation_service import ModerationService
from core.services.native_auth_service import NativeAuthService
from core.services.oauth_nonce_service import OAuthNonceService
from core.services.portfolio_bullet_service import PortfolioBulletService
from core.services.portfolio_chat_conversation_service import (
    PortfolioChatConversationService,
)
from core.services.portfolio_chat_service import PortfolioChatService
from core.services.portfolio_service import PortfolioService
from core.services.portfolio_sync_service import PortfolioSyncService
from core.services.portfolio_website_service import PortfolioWebsiteService
from core.services.profile_service import ProfileService
from core.services.prompt_service import PromptService
from core.services.public_portfolio_service import PublicPortfolioService
from core.services.refresh_token_service import RefreshTokenService
from core.services.resume_generation_service import ResumeGenerationService
from core.services.resume_service import ResumeService
from core.services.website_generator_service import WebsiteGeneratorService
from core.utils.object_id import require_object_id

IMAGE_MAGIC: tuple[bytes, ...] = (
    b"\xff\xd8\xff",
    b"\x89PNG\r\n\x1a\n",
    b"GIF87a",
    b"GIF89a",
    b"RIFF",
)
PDF_MAGIC: tuple[bytes, ...] = (b"%PDF-",)
DOCX_MAGIC: tuple[bytes, ...] = (b"PK\x03\x04",)
PDF_CONTENT_TYPE = "application/pdf"
DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
DOCUMENT_ALLOWED_MAGIC: dict[str, tuple[bytes, ...]] = {
    PDF_CONTENT_TYPE: PDF_MAGIC,
    DOCX_CONTENT_TYPE: DOCX_MAGIC,
}
EXTENSION_CONTENT_TYPES: dict[str, str] = {
    ".pdf": PDF_CONTENT_TYPE,
    ".docx": DOCX_CONTENT_TYPE,
}


def resolve_upload_content_type(
    file: UploadFile,
    allowed_types: dict[str, tuple[bytes, ...]],
) -> str:
    """Resolve an uploaded file's MIME type, falling back to extension when browsers send octet-stream."""
    raw_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    if raw_type in allowed_types:
        return raw_type

    if raw_type in {"", "application/octet-stream"} and file.filename:
        inferred = EXTENSION_CONTENT_TYPES.get(Path(file.filename).suffix.lower())
        if inferred and inferred in allowed_types:
            return inferred

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail=f"Unsupported file type: {file.content_type}",
    )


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
        content_type = resolve_upload_content_type(file, allowed_magic)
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


async def get_current_profile(current_user: CurrentActiveUser) -> Profile:
    """Fetch the current user's profile or raise HTTP 404."""
    profile = await Profile.find_one(
        Profile.user_id == require_object_id(current_user.id)
    )
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile not found",
        )
    return profile


CurrentProfile = Annotated[Profile, Depends(get_current_profile)]


async def get_owned_resource[TDocument: Document](
    model_cls: type[TDocument],
    resource_id: PydanticObjectId,
    user_id: PydanticObjectId,
    label: str = "Resource",
    *,
    forbidden_on_mismatch: bool = False,
) -> TDocument:
    """Fetch a Beanie document by ID and enforce user ownership."""
    doc = await model_cls.get(resource_id)
    if not doc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{label} not found",
        )
    if getattr(doc, "user_id", None) != user_id:
        raise HTTPException(
            status_code=(
                status.HTTP_403_FORBIDDEN
                if forbidden_on_mismatch
                else status.HTTP_404_NOT_FOUND
            ),
            detail=(
                f"Not authorized to access this {label.lower()}"
                if forbidden_on_mismatch
                else f"{label} not found"
            ),
        )
    return doc


_oauth_jwks_cache = JwksCache(
    AiohttpJwksFetcher(),
    ttl_seconds=settings.auth.oauth_jwks_cache_ttl_seconds,
)


def _build_resend_client() -> ResendClient | None:
    api_key = settings.resend.api_key.get_secret_value()
    if not api_key:
        return None
    return ResendClient(api_key=api_key, from_address=settings.resend.from_address)


def get_auth_service() -> AuthService:
    return AuthService()


def get_native_auth_service() -> NativeAuthService:
    return NativeAuthService(
        refresh_token_service=RefreshTokenService(),
        auth_service=AuthService(),
        resend_client=_build_resend_client(),
    )


def get_oauth_id_token_verifier() -> OAuthIdTokenVerifier:
    return OAuthIdTokenVerifier(
        cache=_oauth_jwks_cache,
        google_jwks_url=settings.auth.oauth_google_jwks_url,
        apple_jwks_url=settings.auth.oauth_apple_jwks_url,
        google_issuers=settings.auth.google_oauth_issuer_allowlist,
        apple_issuer=settings.auth.oauth_apple_issuer,
        google_audiences=settings.auth.google_oauth_audience_allowlist,
        apple_audiences=settings.auth.apple_oauth_audience_allowlist,
    )


def get_oauth_nonce_service() -> OAuthNonceService:
    return OAuthNonceService(
        signing_key=settings.auth.jwt_secret_key.get_secret_value(),
        lifetime_seconds=settings.auth.oauth_nonce_cookie_max_age_seconds,
    )


def get_portfolio_service() -> PortfolioService:
    return PortfolioService()


def get_latex_service(
    portfolio_service: PortfolioService = Depends(get_portfolio_service),
) -> LatexService:
    return LatexService(portfolio_service=portfolio_service)


def get_prompt_service() -> PromptService:
    return PromptService()


def get_llm_service() -> LLMService:
    return LLMService()


def get_github_repo_context_service() -> GitHubRepoContextService:
    return GitHubRepoContextService()


def get_portfolio_bullet_service(
    llm_service: LLMService = Depends(get_llm_service),
) -> PortfolioBulletService:
    return PortfolioBulletService(llm_service=llm_service)


def get_portfolio_sync_service(
    bullet_service: PortfolioBulletService = Depends(get_portfolio_bullet_service),
    github_service: GitHubRepoContextService = Depends(get_github_repo_context_service),
) -> PortfolioSyncService:
    return PortfolioSyncService(
        bullet_service=bullet_service,
        github_service=github_service,
    )


def get_document_parser_service(
    llm_service: LLMService = Depends(get_llm_service),
) -> DocumentParserService:
    return DocumentParserService(llm_service=llm_service)


def get_job_extractor() -> JobExtractor:
    return JobExtractor()


def get_job_service(
    llm_service: LLMService = Depends(get_llm_service),
    prompt_service: PromptService = Depends(get_prompt_service),
    job_extractor: JobExtractor = Depends(get_job_extractor),
) -> JobService:
    return JobService(
        llm_service=llm_service,
        prompt_service=prompt_service,
        job_extractor=job_extractor,
    )


def get_resume_service(
    job_service: JobService = Depends(get_job_service),
) -> ResumeService:
    return ResumeService(job_service=job_service)


def get_profile_service() -> ProfileService:
    return ProfileService()


def get_cover_letter_service(
    job_service: JobService = Depends(get_job_service),
) -> CoverLetterService:
    return CoverLetterService(job_service=job_service)


def get_resume_generation_service(
    prompt_service: PromptService = Depends(get_prompt_service),
    profile_service: ProfileService = Depends(get_profile_service),
    portfolio_service: PortfolioService = Depends(get_portfolio_service),
    llm_service: LLMService = Depends(get_llm_service),
    latex_service: LatexService = Depends(get_latex_service),
    job_service: JobService = Depends(get_job_service),
) -> ResumeGenerationService:
    return ResumeGenerationService(
        prompt_service=prompt_service,
        profile_service=profile_service,
        portfolio_service=portfolio_service,
        llm_service=llm_service,
        latex_service=latex_service,
        job_service=job_service,
    )


def get_cover_letter_generation_service(
    llm_service: LLMService = Depends(get_llm_service),
    latex_service: LatexService = Depends(get_latex_service),
    prompt_service: PromptService = Depends(get_prompt_service),
) -> CoverLetterGenerationService:
    return CoverLetterGenerationService(
        latex_service=latex_service,
        llm_service=llm_service,
        prompt_service=prompt_service,
    )


def get_aws_deployment_service() -> AWSDeploymentService:
    return AWSDeploymentService()


def get_website_generator_service() -> WebsiteGeneratorService:
    return WebsiteGeneratorService()


def get_portfolio_chat_service(
    llm_service: LLMService = Depends(get_llm_service),
) -> PortfolioChatService:
    return PortfolioChatService(llm_service=llm_service)


def get_portfolio_chat_conversation_service() -> PortfolioChatConversationService:
    return PortfolioChatConversationService()


def get_portfolio_website_service(
    aws_service: AWSDeploymentService = Depends(get_aws_deployment_service),
    generator_service: WebsiteGeneratorService = Depends(get_website_generator_service),
) -> PortfolioWebsiteService:
    return PortfolioWebsiteService(
        aws_deployment_service=aws_service,
        website_generator_service=generator_service,
    )


def get_public_portfolio_service() -> PublicPortfolioService:
    return PublicPortfolioService()


def get_email_resume_service() -> EmailResumeService:
    return build_email_resume_service()


def get_application_profile_service() -> ApplicationProfileService:
    return ApplicationProfileService()


def get_job_application_service(
    application_profile_service: ApplicationProfileService = Depends(
        get_application_profile_service
    ),
    resume_service: ResumeService = Depends(get_resume_service),
    resume_generation_service: ResumeGenerationService = Depends(
        get_resume_generation_service
    ),
    job_service: JobService = Depends(get_job_service),
    cover_letter_service: CoverLetterService = Depends(get_cover_letter_service),
    cover_letter_generation_service: CoverLetterGenerationService = Depends(
        get_cover_letter_generation_service
    ),
) -> JobApplicationService:
    return JobApplicationService(
        application_profile_service=application_profile_service,
        resume_service=resume_service,
        resume_generation_service=resume_generation_service,
        job_service=job_service,
        cover_letter_service=cover_letter_service,
        cover_letter_generation_service=cover_letter_generation_service,
    )


def get_account_data_service() -> AccountDataService:
    return AccountDataService()


def get_legal_service() -> LegalService:
    return LegalService()


def get_moderation_service() -> ModerationService:
    return ModerationService()


__all__ = [
    "AuthenticatedUser",
    "CurrentActiveUser",
    "CurrentProfile",
    "CurrentSuperuser",
    "CurrentUser",
    "DOCX_CONTENT_TYPE",
    "DOCX_MAGIC",
    "DOCUMENT_ALLOWED_MAGIC",
    "IMAGE_MAGIC",
    "PDF_CONTENT_TYPE",
    "PDF_MAGIC",
    "get_account_data_service",
    "get_application_profile_service",
    "get_auth_service",
    "get_aws_deployment_service",
    "get_cover_letter_generation_service",
    "get_cover_letter_service",
    "get_current_active_user",
    "get_current_profile",
    "get_current_user",
    "get_document_parser_service",
    "get_email_resume_service",
    "get_github_repo_context_service",
    "get_job_application_service",
    "get_job_extractor",
    "get_job_service",
    "get_latex_service",
    "get_legal_service",
    "get_llm_service",
    "get_moderation_service",
    "get_native_auth_service",
    "get_oauth_id_token_verifier",
    "get_oauth_nonce_service",
    "get_owned_resource",
    "get_portfolio_bullet_service",
    "get_portfolio_chat_conversation_service",
    "get_portfolio_chat_service",
    "get_portfolio_service",
    "get_portfolio_sync_service",
    "get_portfolio_website_service",
    "get_profile_service",
    "get_prompt_service",
    "get_public_portfolio_service",
    "get_resume_generation_service",
    "get_resume_service",
    "get_website_generator_service",
    "parse_object_id",
    "require_scopes",
    "validate_upload",
]
