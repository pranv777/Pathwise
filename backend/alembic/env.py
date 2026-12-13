from __future__ import annotations

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from app import llm_quota  # noqa: F401
from app.admin import models as admin_models  # noqa: F401
from app.auth import models  # noqa: F401  (registers tables on Base.metadata)
from app.auth.db import Base
from app.config import settings
from app.rag import models as rag_models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# '%' must be doubled because ConfigParser interpolates values.
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            version_table_schema=connection.dialect.default_schema_name,
            # With an explicit version schema, reflected default-schema tables
            # still have schema=None. Never treat the version table as app data.
            include_name=lambda name, type_, parent_names: (
                not (type_ == "table" and name == "alembic_version")
            ),
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
