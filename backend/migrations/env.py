from alembic import context
from sqlalchemy import engine_from_config, pool

from haulbook import models  # noqa: F401  (registers tables)
from haulbook.config import get_settings
from haulbook.db import Base

config = context.config
config.set_main_option("sqlalchemy.url", get_settings().database_url)


def run() -> None:
    connectable = engine_from_config(config.get_section(config.config_ini_section), prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run()
