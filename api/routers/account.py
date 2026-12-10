"""Authenticated account export, deletion, and user session endpoints."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status

from api.deps import CurrentActiveUser, CurrentUser, get_auth_service
from api.schemas.account import (
    AccountDeletionRequestBody,
    AccountDeletionStatus,
    AccountExportStatus,
)
from api.schemas.auth import UpdateSetupProgressRequest, UserSetupProgressResponse
from config.settings import settings
from core.exceptions.base import NotFoundException
from core.models.data_rights import (
    AccountDeletionRequest,
    AccountExportRequest,
    DeletionStatus,
    ExportStatus,
)
from core.services.account_data_service import AccountDataService
from core.services.auth_service import AuthService
from core.utils.object_id import require_object_id

router = APIRouter(prefix="/account", tags=["account"])
auth_me_router = APIRouter(tags=["auth"])


def get_account_data_service() -> AccountDataService:
    return AccountDataService()


def _api_base_url() -> str:
    return f"{settings.public_api_base_url}/api/v1"


def _export_status(
    export: AccountExportRequest | None,
    service: AccountDataService,
) -> AccountExportStatus:
    if export is None:
        return AccountExportStatus(status="not_requested")
    status = export.status
    download_url = service.download_url(export, _api_base_url())
    if status == ExportStatus.READY and download_url is None:
        status = ExportStatus.EXPIRED
    return AccountExportStatus(
        request_id=str(export.id),
        status=status,
        created_at=export.created_at,
        completed_at=export.completed_at,
        expires_at=export.expires_at,
        download_url=download_url,
        error_message=export.error_message,
    )


def _deletion_status(
    deletion: AccountDeletionRequest | None,
) -> AccountDeletionStatus:
    if deletion is None:
        return AccountDeletionStatus(status="not_requested", can_cancel=False)
    return AccountDeletionStatus(
        request_id=str(deletion.id),
        status=deletion.status,
        requested_at=deletion.requested_at,
        scheduled_for=deletion.scheduled_for,
        can_cancel=deletion.status == DeletionStatus.PENDING,
    )


@router.get("/exports/latest", response_model=AccountExportStatus)
async def latest_account_export(
    current_user: CurrentUser,
    service: AccountDataService = Depends(get_account_data_service),
) -> AccountExportStatus:
    export = await service.latest_export(require_object_id(current_user.id))
    return _export_status(export, service)


@router.post("/exports", response_model=AccountExportStatus)
async def request_account_export(
    current_user: CurrentUser,
    service: AccountDataService = Depends(get_account_data_service),
) -> AccountExportStatus:
    export = await service.request_export(current_user)
    return _export_status(export, service)


@router.get("/exports/{export_id}/download", name="download_account_export")
async def download_account_export(
    export_id: str,
    token: str,
    service: AccountDataService = Depends(get_account_data_service),
) -> Response:
    archive, filename = await service.get_download(export_id, token)
    return Response(
        content=archive,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/deletion", response_model=AccountDeletionStatus)
async def get_account_deletion(
    current_user: CurrentUser,
    service: AccountDataService = Depends(get_account_data_service),
) -> AccountDeletionStatus:
    deletion = await service.deletion_status(require_object_id(current_user.id))
    return _deletion_status(deletion)


@router.post("/deletion", response_model=AccountDeletionStatus)
async def request_account_deletion(
    body: AccountDeletionRequestBody,
    current_user: CurrentUser,
    service: AccountDataService = Depends(get_account_data_service),
) -> AccountDeletionStatus:
    deletion = await service.request_deletion(current_user, body.current_password)
    return _deletion_status(deletion)


@router.delete("/deletion", response_model=AccountDeletionStatus)
async def cancel_account_deletion(
    current_user: CurrentUser,
    service: AccountDataService = Depends(get_account_data_service),
) -> AccountDeletionStatus:
    deletion = await service.cancel_deletion(current_user)
    return _deletion_status(deletion)


@auth_me_router.get("/me", response_model=dict[str, Any])
async def get_current_user_info(current_user: CurrentActiveUser) -> dict[str, Any]:
    """Get current authenticated user summary."""
    return {
        "id": str(current_user.id),
        "username": current_user.username,
        "email": current_user.email,
        "is_active": current_user.is_active,
        "is_superuser": current_user.is_superuser,
        "email_verified": current_user.email_verified,
        "auth_provider": current_user.auth_provider,
        "last_login": current_user.last_login,
        "last_active": current_user.last_active,
        "is_new_user": current_user.is_new_user,
        "current_setup_step": current_user.current_setup_step,
    }


@auth_me_router.put(
    "/users/me/setup-progress", response_model=UserSetupProgressResponse
)
async def update_setup_progress(
    request: UpdateSetupProgressRequest,
    current_user: CurrentActiveUser,
    auth_service: AuthService = Depends(get_auth_service),
) -> UserSetupProgressResponse:
    """Update the current user's onboarding setup progress."""
    try:
        updated_user = await auth_service.update_user_setup_progress(
            user_id=current_user.id,
            current_setup_step=request.current_setup_step,
            setup_completed=request.setup_completed,
        )
    except NotFoundException as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc.message)
        ) from exc
    return UserSetupProgressResponse(
        id=str(updated_user.id),
        email=updated_user.email,
        is_new_user=updated_user.is_new_user,
        current_setup_step=updated_user.current_setup_step,
        message="User setup progress updated successfully.",
    )
