"""Alembic environment for the engine: its own history, in the saa schema.

Runs as the engine's own login, which owns ``saa`` and can create nothing
elsewhere. The schema is made by deploy/create-saa-login.sh (the login cannot
create schemas), and the version table lives inside it.
"""
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool, text

from alembic import context

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

import saa.models  # noqa: F401, E402
from saa.base import SCHEMA, SaaModel  # noqa: E402

target_metadata = SaaModel.metadata


def _get_url() -> str:
    from saa.config import settings

    return settings.url


def _include_name(name, type_, parent_names):
    if type_ == "schema":
        return name == SCHEMA
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=_get_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        version_table_schema=SCHEMA,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _get_url()
    connectable = engine_from_config(configuration, prefix="sqlalchemy.", poolclass=pool.NullPool)

    with connectable.connect() as connection:
        owner = connection.execute(
            text("select pg_get_userbyid(nspowner) from pg_namespace where nspname = :s"),
            {"s": SCHEMA},
        ).scalar()
        # End the check's transaction, so the migrations' own is the one committed.
        connection.commit()
        if owner is None:
            raise SystemExit(
                "The saa schema does not exist. Create the engine's login first "
                "(deploy/create-saa-login.sh, or saa/sql/create_login.sql)."
            )
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            include_name=_include_name,
            version_table_schema=SCHEMA,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
