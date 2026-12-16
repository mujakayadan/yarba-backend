"""Profile router for the API."""

from datetime import UTC, datetime
from typing import Annotated

from beanie import PydanticObjectId
from bson import ObjectId
from fastapi import APIRouter, Depends, File, HTTPException, Path, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from api.deps import (
    IMAGE_MAGIC,
    CurrentActiveUser,
    get_profile_service,
    validate_upload,
)
from api.schemas.profile import (
    LifeStoryPatch,
    PersonalInfoUpdate,
    ProfileCreate,
    ProfilePatch,
    ProfileResponse,
    ProfileUpdate,
    PromptPreferencesUpdate,
    SignatureResponse,
    SystemPreferencesUpdate,
)
from config.logging_config import get_logger
from config.settings import settings
from core.exceptions.base import NotFoundException
from core.models.profile import (
    PersonalInformation,
    Profile,
    PromptPreferences,
    SystemPreferences,
)
from core.schemas.application_preferences import (
    ApplicationPreferences,
    DemographicConsent,
    Demographics,
    LogisticsPreferences,
    WorkEligibility,
)
from core.services.profile_service import ProfileService
from core.utils.field_encryption import FieldEncryptionError, decrypt_json, encrypt_json
from core.utils.object_id import require_object_id
from core.utils.storage import get_storage_provider

router = APIRouter()
logger = get_logger(__name__)


class ProfilePictureResponse(BaseModel):
    profile_picture_key: str | None = None


class ApplicationPreferencesUpdate(BaseModel):
    """Update eligibility and logistics preferences."""

    work_eligibility: WorkEligibility | None = None
    logistics: LogisticsPreferences | None = None

    model_config = ConfigDict(extra="forbid")


class DemographicConsentUpdate(BaseModel):
    consented: bool

    model_config = ConfigDict(extra="forbid")


class ApplyCredentialsUpdate(BaseModel):
    """Store a careers-site password for automated apply flows."""

    password: str = Field(..., min_length=8, max_length=128)

    model_config = ConfigDict(extra="forbid")


class ApplyCredentialsStatus(BaseModel):
    configured: bool

    model_config = ConfigDict(extra="forbid")


async def _require_user_profile(
    profile_service: ProfileService, user_id: PydanticObjectId
) -> Profile:
    profile = await profile_service.get_profile_by_user_id(user_id)
    if not profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found"
        )
    return profile


@router.get("/me", response_model=ProfileResponse)
async def get_my_profile(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Get or auto-create the current user's profile."""
    try:
        return await profile_service.get_profile_by_user_id(current_user.id)
    except NotFoundException:
        return await profile_service.create_for_user(
            user=current_user, email=current_user.email, full_name=None
        )


@router.post("/", response_model=ProfileResponse, status_code=status.HTTP_201_CREATED)
async def create_profile(
    profile_data: ProfileCreate,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Create a new profile for the current user."""
    try:
        if await profile_service.get_profile_by_user_id(current_user.id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User already has a profile",
            )
    except NotFoundException:
        pass

    prefs = profile_data.preferences or {}
    profile = Profile(
        user_id=current_user.id,
        personal_information=PersonalInformation(
            **profile_data.personal_information.model_dump()
        ),
        prompt_preferences=PromptPreferences(**prefs["prompt"])
        if "prompt" in prefs
        else PromptPreferences(),
        system_preferences=SystemPreferences(**prefs["system"])
        if "system" in prefs
        else SystemPreferences(),
    )
    return await profile_service.create_profile(profile)


@router.put("/me", response_model=ProfileResponse)
async def update_my_profile(
    profile_data: ProfileUpdate,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Update the current user's profile."""
    profile = await _require_user_profile(profile_service, current_user.id)
    if profile_data.personal_information:
        personal_info_data = profile_data.personal_information.model_dump(
            exclude_unset=True
        )
        if personal_info_data:
            pid = require_object_id(profile.id)
            await profile_service.update_personal_information(
                profile_id=pid, personal_information=personal_info_data
            )
            profile = await profile_service.get_profile_by_id(pid)
    return profile


@router.patch("/me", response_model=ProfileResponse)
async def patch_my_profile(
    profile_data: ProfilePatch,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Patch specific fields of the current user's profile."""
    profile = await _require_user_profile(profile_service, current_user.id)
    update_data = profile_data.model_dump(exclude_unset=True)
    if not update_data:
        return profile
    for field, value in update_data.items():
        setattr(profile, field, value)
    return await profile_service.update_profile(profile)


@router.patch("/me/personal-information", response_model=ProfileResponse)
async def patch_my_personal_info(
    personal_info_data: PersonalInfoUpdate,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Patch personal information on the current user's profile."""
    profile = await _require_user_profile(profile_service, current_user.id)
    update = personal_info_data.model_dump(exclude_unset=True)
    if update:
        pid = require_object_id(profile.id)
        await profile_service.update_personal_information(
            profile_id=pid, personal_information=update
        )
        profile = await profile_service.get_profile_by_id(pid)
    return profile


@router.get("/me/personal-information", response_model=PersonalInformation)
async def get_my_personal_info(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Get personal information for the current user's profile."""
    profile = await _require_user_profile(profile_service, current_user.id)
    if not profile.personal_information:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Personal information not found for this profile.",
        )
    return profile.personal_information


@router.get("/{profile_id}", response_model=ProfileResponse)
async def get_profile(
    profile_id: Annotated[str, Path(..., description="Profile ID")],
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Get a profile by ID (must be owner or public)."""
    if not ObjectId.is_valid(profile_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid profile ID format",
        )
    profile = await profile_service.get_profile_by_id(PydanticObjectId(profile_id))
    if profile.user_id != current_user.id:
        privacy = (
            profile.system_preferences.privacy if profile.system_preferences else {}
        )
        if privacy.get("profile_visibility") != "public":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to access this profile",
            )
    return profile


@router.patch("/me/life-story", response_model=ProfileResponse)
async def patch_my_life_story(
    life_story_data: LifeStoryPatch,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Update life story on the current user's profile."""
    profile = await _require_user_profile(profile_service, current_user.id)
    profile.life_story = life_story_data.life_story
    return await profile_service.update_profile(profile)


async def _validate_image(file: UploadFile) -> bytes:
    return await validate_upload(
        file,
        max_bytes=settings.storage.max_image_size,
        allowed_magic=IMAGE_MAGIC,
        allowed_content_types=set(settings.storage.allowed_image_types),
        verify_image=True,
    )


@router.post("/me/profile-picture", response_model=ProfilePictureResponse)
async def upload_profile_picture(
    current_user: CurrentActiveUser,
    file: UploadFile = File(...),
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Upload a profile picture image."""
    await _validate_image(file)
    profile = await _require_user_profile(profile_service, current_user.id)
    storage = get_storage_provider()
    if profile.profile_picture_key:
        await storage.delete_file(profile.profile_picture_key)
    filename = await storage.save_profile_picture(file, str(current_user.id))
    profile.profile_picture_key = filename
    await profile_service.update_profile(profile)
    return {"profile_picture_key": filename}


@router.delete("/me/profile-picture", response_model=ProfilePictureResponse)
async def delete_my_profile_picture(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Delete the current user's profile picture."""
    profile = await _require_user_profile(profile_service, current_user.id)
    if profile.profile_picture_key:
        await get_storage_provider().delete_file(profile.profile_picture_key)
        profile.profile_picture_key = None
        await profile_service.update_profile(profile)
    return {"profile_picture_key": None}


@router.get("/me/profile-picture", response_model=ProfilePictureResponse)
async def get_my_profile_picture(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Get the current user's profile picture key."""
    profile = await _require_user_profile(profile_service, current_user.id)
    return {"profile_picture_key": profile.profile_picture_key}


@router.post("/me/signature", response_model=SignatureResponse)
async def upload_signature(
    current_user: CurrentActiveUser,
    file: UploadFile = File(...),
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Upload a signature image."""
    content = await _validate_image(file)
    profile = await _require_user_profile(profile_service, current_user.id)
    storage = get_storage_provider()
    if profile.signature_key:
        await storage.delete_file(profile.signature_key)
    signature_key = await storage.save_signature(content, str(current_user.id))
    profile.signature_key = signature_key
    await profile_service.update_profile(profile)
    return {
        "signature_key": signature_key,
        "signature_url": storage.get_url(signature_key),
    }


@router.delete("/me/signature", response_model=SignatureResponse)
async def delete_my_signature(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Delete the current user's signature."""
    profile = await _require_user_profile(profile_service, current_user.id)
    if profile.signature_key:
        await get_storage_provider().delete_file(profile.signature_key)
        profile.signature_key = None
        await profile_service.update_profile(profile)
    return {"signature_key": None, "signature_url": None}


@router.get("/me/signature", response_model=SignatureResponse)
async def get_my_signature(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
):
    """Get the current user's signature key and URL."""
    profile = await _require_user_profile(profile_service, current_user.id)
    signature_url = await profile_service.get_signature_url(current_user.id)
    return {"signature_key": profile.signature_key, "signature_url": signature_url}


@router.put("/me/preferences/prompt", response_model=ProfileResponse)
async def update_my_prompt_preferences(
    preferences_data: PromptPreferencesUpdate,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> Profile:
    """Update the current user's prompt preferences."""
    updated = await profile_service.update_prompt_preferences(
        user_id=current_user.id,
        update_data=preferences_data.model_dump(exclude_unset=True),
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update prompt preferences.",
        )
    return await _require_user_profile(profile_service, current_user.id)


@router.put("/me/preferences/system", response_model=ProfileResponse)
async def update_my_system_preferences(
    preferences_data: SystemPreferencesUpdate,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> Profile:
    """Update the current user's system preferences."""
    updated = await profile_service.update_system_preferences(
        user_id=current_user.id,
        update_data=preferences_data.model_dump(exclude_unset=True),
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update system preferences.",
        )
    return await _require_user_profile(profile_service, current_user.id)


@router.get("/me/application-preferences", response_model=ApplicationPreferences)
async def get_application_preferences(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> ApplicationPreferences:
    return (
        await _require_user_profile(profile_service, current_user.id)
    ).application_preferences


@router.put("/me/application-preferences", response_model=ApplicationPreferences)
async def update_application_preferences(
    body: ApplicationPreferencesUpdate,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> ApplicationPreferences:
    profile = await _require_user_profile(profile_service, current_user.id)
    if body.work_eligibility is not None:
        profile.application_preferences.work_eligibility = body.work_eligibility
    if body.logistics is not None:
        profile.application_preferences.logistics = body.logistics
    profile.updated_at = datetime.now(UTC)
    await profile.save()
    return profile.application_preferences


@router.put(
    "/me/application-preferences/consent", response_model=ApplicationPreferences
)
async def update_demographic_consent(
    body: DemographicConsentUpdate,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> ApplicationPreferences:
    profile = await _require_user_profile(profile_service, current_user.id)
    consent = profile.application_preferences.demographic_consent
    consent.consented = body.consented
    consent.consented_at = datetime.now(UTC) if body.consented else None
    profile.updated_at = datetime.now(UTC)
    await profile.save()
    return profile.application_preferences


@router.put("/me/application-preferences/demographics", response_model=Demographics)
async def update_demographics(
    body: Demographics,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> Demographics:
    profile = await _require_user_profile(profile_service, current_user.id)
    if not profile.application_preferences.demographic_consent.consented:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Demographic consent is required before storing EEO data",
        )
    try:
        profile.demographics_encrypted = encrypt_json(body.model_dump(mode="json"))
    except FieldEncryptionError as exc:
        logger.error(
            "Field encryption unavailable for user %s: %s", current_user.id, exc
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Encrypted storage is temporarily unavailable. Please try again later.",
        ) from exc
    profile.updated_at = datetime.now(UTC)
    await profile.save()
    return body


@router.get("/me/application-preferences/demographics", response_model=Demographics)
async def get_demographics(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> Demographics:
    profile = await _require_user_profile(profile_service, current_user.id)
    if not profile.demographics_encrypted:
        return Demographics()
    try:
        data = decrypt_json(profile.demographics_encrypted)
    except FieldEncryptionError as exc:
        logger.error(
            "Field encryption unavailable for user %s: %s", current_user.id, exc
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Encrypted storage is temporarily unavailable. Please try again later.",
        ) from exc
    return Demographics.model_validate(data)


@router.delete(
    "/me/application-preferences/demographics",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_demographics(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> None:
    profile = await _require_user_profile(profile_service, current_user.id)
    profile.demographics_encrypted = None
    profile.application_preferences.demographic_consent = DemographicConsent()
    profile.updated_at = datetime.now(UTC)
    await profile.save()


@router.get(
    "/me/application-preferences/apply-credentials",
    response_model=ApplyCredentialsStatus,
)
async def get_apply_credentials_status(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> ApplyCredentialsStatus:
    profile = await _require_user_profile(profile_service, current_user.id)
    return ApplyCredentialsStatus(configured=bool(profile.apply_credentials_encrypted))


@router.put(
    "/me/application-preferences/apply-credentials",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def update_apply_credentials(
    body: ApplyCredentialsUpdate,
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> None:
    profile = await _require_user_profile(profile_service, current_user.id)
    try:
        profile.apply_credentials_encrypted = encrypt_json({"password": body.password})
    except FieldEncryptionError as exc:
        logger.error(
            "Field encryption unavailable for user %s: %s", current_user.id, exc
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Encrypted storage is temporarily unavailable. Please try again later.",
        ) from exc
    profile.updated_at = datetime.now(UTC)
    await profile.save()


@router.delete(
    "/me/application-preferences/apply-credentials",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def delete_apply_credentials(
    current_user: CurrentActiveUser,
    profile_service: ProfileService = Depends(get_profile_service),
) -> None:
    profile = await _require_user_profile(profile_service, current_user.id)
    profile.apply_credentials_encrypted = None
    profile.updated_at = datetime.now(UTC)
    await profile.save()
