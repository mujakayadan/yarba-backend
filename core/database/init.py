"""PostgreSQL engine shared by API requests and the job worker."""

from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from config.settings import settings

engine = create_async_engine(
    make_url(settings.database.url).set(drivername="postgresql+psycopg"),
    connect_args={"options": "-c timezone=UTC"},
    pool_pre_ping=True,
    hide_parameters=True,
)


async def init_db() -> AsyncEngine:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1 FROM users LIMIT 1"))
    return engine


async def expire_records() -> None:
    from datetime import UTC, datetime

    from core.database import tables

    current = datetime.now(UTC)
    async with engine.begin() as conn:
        for column in (
            tables.auth_action_tokens.c.expires_at,
            tables.oauth_nonces.c.expires_at,
            tables.portfolio_chat_conversations.c.expires_at,
            tables.refresh_token_sessions.c.expires_at,
            tables.resume_jobs.c.expires,
            tables.abuse_reports.c.retention_expires_at,
            tables.moderation_audit_events.c.retention_expires_at,
        ):
            await conn.execute(column.table.delete().where(column <= current))
