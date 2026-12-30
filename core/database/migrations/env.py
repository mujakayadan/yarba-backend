"""Run transactional PostgreSQL schema migrations."""

from alembic import context
from sqlalchemy import create_engine, make_url

from config.settings import assert_safe_environment, settings
from core.database.tables import metadata

assert_safe_environment()
url = make_url(settings.database.url).set(drivername="postgresql+psycopg")
with create_engine(url, hide_parameters=True).begin() as connection:
    context.configure(connection=connection, target_metadata=metadata)
    with context.begin_transaction():
        context.run_migrations()
