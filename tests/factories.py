"""Test data factories aligned with current SQLAlchemy models."""

from core.database.record import RecordId
from core.models.cover_letter import CoverLetter
from core.models.portfolio import Portfolio
from core.models.profile import PersonalInformation, Profile
from core.models.resume import Resume
from core.models.user import User


def make_user(
    *,
    email: str = "test@example.com",
    username: str = "testuser",
    firebase_uid: str | None = None,
    auth_provider: str = "password",
    **kwargs,
) -> User:
    return User(
        email=email,
        username=username,
        firebase_uid=firebase_uid,
        auth_provider=auth_provider,
        is_active=True,
        email_verified=True,
        **kwargs,
    )


def make_profile(
    *,
    user_id: RecordId,
    email: str = "test@example.com",
    **kwargs,
) -> Profile:
    personal = kwargs.pop(
        "personal_information",
        PersonalInformation(email=email, full_name="Test User"),
    )
    return Profile(
        user_id=user_id,
        personal_information=personal,
        **kwargs,
    )


def make_portfolio(
    *,
    user_id: RecordId,
    profile_id: RecordId,
    **kwargs,
) -> Portfolio:
    return Portfolio(
        user_id=user_id,
        profile_id=profile_id,
        **kwargs,
    )


def make_resume(
    *,
    user_id: RecordId,
    profile_id: RecordId,
    portfolio_id: RecordId,
    **kwargs,
) -> Resume:
    defaults = {
        "title": "Test Resume",
        "template_id": "default",
        "job_description": "Software engineer role requiring Python.",
        "content": {"summary": "Experienced developer."},
    }
    defaults.update(kwargs)
    return Resume(
        user_id=user_id,
        profile_id=profile_id,
        portfolio_id=portfolio_id,
        **defaults,
    )


def make_cover_letter(
    *,
    user_id: RecordId,
    resume_id: RecordId,
    profile_id: RecordId | None = None,
    portfolio_id: RecordId | None = None,
    **kwargs,
) -> CoverLetter:
    defaults = {
        "template_id": "default",
        "content": "Dear hiring manager, this is a test cover letter.",
    }
    defaults.update(kwargs)
    return CoverLetter(
        user_id=user_id,
        resume_id=resume_id,
        profile_id=profile_id,
        portfolio_id=portfolio_id,
        **defaults,
    )
