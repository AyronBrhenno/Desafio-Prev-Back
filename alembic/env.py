"""Ambiente Alembic: usa DATABASE_URL das configurações e o metadata de todos os modelos."""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import app.models  # noqa: F401  (registra modelos)
from app.core.config import get_settings
from app.core.database import Base
from app.models.base import SCHEMA_ACERVO, SCHEMA_AUD, SCHEMA_OP

config = context.config
config.set_main_option("sqlalchemy.url", get_settings().database_url)
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
SCHEMAS = {SCHEMA_OP, SCHEMA_ACERVO, SCHEMA_AUD}


def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name in SCHEMAS
    return True


def run_migrations_offline() -> None:
    context.configure(url=config.get_main_option("sqlalchemy.url"), target_metadata=target_metadata,
                      literal_binds=True, include_schemas=True, include_name=include_name,
                      version_table_schema=SCHEMA_OP)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(config.get_section(config.config_ini_section, {}), prefix="sqlalchemy.",
                                     poolclass=pool.NullPool)
    with connectable.connect() as connection:
        for s in sorted(SCHEMAS):
            connection.exec_driver_sql(f"CREATE SCHEMA IF NOT EXISTS {s}")
        connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata, include_schemas=True,
                          include_name=include_name, version_table_schema=SCHEMA_OP, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
