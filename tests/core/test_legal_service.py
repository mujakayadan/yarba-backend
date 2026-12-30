"""Legal version validation and acceptance evidence tests."""

import pytest

from api.schemas.legal import LegalAcceptanceRequest
from core.constants.legal_documents import LEGAL_VERSION
from core.database.record import RecordId
from core.exceptions.base import ValidationException
from core.models.legal import LegalAcceptance, LegalDocumentType
from core.services.legal_service import LegalService


def _request(version: str = LEGAL_VERSION) -> LegalAcceptanceRequest:
    return LegalAcceptanceRequest(
        terms_version=version,
        acceptable_use_version=version,
        privacy_version=version,
        ai_data_use_version=version,
        terms_accepted=True,
        acceptable_use_accepted=True,
        privacy_acknowledged=True,
        ai_data_use_acknowledged=True,
        minimum_age_confirmed=True,
        acceptance_surface="settings_reacceptance",
    )


@pytest.mark.asyncio
async def test_acceptance_is_versioned_and_idempotent(postgres_db: object) -> None:
    service = LegalService()
    user_id = RecordId()

    first = await service.accept(user_id, _request())
    second = await service.accept(user_id, _request())

    assert first.requires_acceptance is False
    assert second.requires_acceptance is False
    stored = await LegalAcceptance.find({"user_id": user_id}).to_list()
    assert len(stored) == 4
    assert {item.document_type for item in stored} == {
        LegalDocumentType.TERMS,
        LegalDocumentType.ACCEPTABLE_USE,
        LegalDocumentType.PRIVACY,
        LegalDocumentType.AI_DATA_USE,
    }


@pytest.mark.asyncio
async def test_stale_legal_version_is_rejected(postgres_db: object) -> None:
    service = LegalService()

    with pytest.raises(ValidationException):
        await service.validate(_request("2026-08-18"))
