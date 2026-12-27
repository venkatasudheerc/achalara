"""Shared fixtures.

Tests marked ``postgres`` need a Postgres database where the engine's login
exists (saa/sql/create_login.sql has been run) and two addresses:

  SAA_DATABASE_URL     the engine's own login
  SAA_TEST_ADMIN_URL   the database's owner, to set up and remove probe tables

Without them those tests are skipped. Use a database made for tests, never one
holding real data: the probes are invented and removed afterwards.
"""
import os

import pytest
from sqlalchemy import create_engine, text

ADMIN_URL = os.environ.get("SAA_TEST_ADMIN_URL", "")
ENGINE_URL = os.environ.get("SAA_DATABASE_URL", "")


def pytest_collection_modifyitems(config, items):
    if ADMIN_URL and ENGINE_URL:
        return
    skip = pytest.mark.skip(reason="set SAA_DATABASE_URL and SAA_TEST_ADMIN_URL to run")
    for item in items:
        if "postgres" in item.keywords:
            item.add_marker(skip)


def pytest_configure(config):
    config.addinivalue_line("markers", "postgres: needs a Postgres database with the engine's login")


@pytest.fixture
def admin():
    eng = create_engine(ADMIN_URL)
    yield eng
    eng.dispose()


@pytest.fixture
def engine_login():
    eng = create_engine(ENGINE_URL)
    yield eng
    eng.dispose()


@pytest.fixture
def probes(admin):
    """An invented table in each schema the engine must not read."""
    with admin.begin() as conn:
        made = {
            s: conn.execute(text("select to_regnamespace(:s) is null"), {"s": s}).scalar_one()
            for s in ("perf", "md")
        }
        for schema, missing in made.items():
            if missing:
                conn.execute(text(f"create schema {schema}"))
        for schema in ("public", "perf", "md"):
            conn.execute(text(f"create table {schema}.saa_probe (figure int)"))
            conn.execute(text(f"insert into {schema}.saa_probe values (1)"))
    yield ("public", "perf", "md")
    with admin.begin() as conn:
        for schema in ("public", "perf", "md"):
            conn.execute(text(f"drop table if exists {schema}.saa_probe"))
        for schema, missing in made.items():
            if missing:
                conn.execute(text(f"drop schema {schema}"))
