from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from config.settings import get_settings
from src.models.base import Base
import src.models.identity  # noqa: F401  - registers tables on Base.metadata
import src.models.facts  # noqa: F401
import src.models.governance  # noqa: F401
import src.models.sleeper  # noqa: F401
import src.models.ratings  # noqa: F401
import src.models.ledger  # noqa: F401

config = context.config

# Alembic is synchronous, so use the psycopg DSN rather than the asyncpg one.
config.set_main_option("sqlalchemy.url", get_settings().sync_database_url)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def include_object(obj, name, type_, reflected, compare_to):
    # Some tables and indexes exist only in raw-SQL migrations, with no ORM model. Compare only
    # what the models declare, so autogenerate and `alembic check` catch a model change without
    # a migration instead of proposing to drop those objects.
    return not (reflected and compare_to is None)


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, compare_type=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
