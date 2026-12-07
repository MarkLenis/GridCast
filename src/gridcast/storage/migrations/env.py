"""Alembic environment: URL from the config, else from GRIDCAST_DATABASE_URL."""

from alembic import context
from sqlalchemy import create_engine

from gridcast.settings import Settings
from gridcast.storage.models import Base

config = context.config
url = config.get_main_option("sqlalchemy.url") or Settings().database_url.get_secret_value()

if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    with create_engine(url).connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
