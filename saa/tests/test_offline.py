"""Checks that need no database."""
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from saa.__main__ import main
from saa.config import SaaSettings
from saa.status import Status

HERE = Path(__file__).resolve().parents[1]


def test_postgres_scheme_is_corrected():
    settings = SaaSettings(saa_database_url="postgres://u:p@h/d")
    assert settings.url == "postgresql://u:p@h/d"


def test_no_address_says_so():
    with pytest.raises(ValueError, match="SAA_DATABASE_URL"):
        SaaSettings(saa_database_url="", _env_file=None).url


def test_one_line_of_migrations():
    config = Config(str(HERE / "alembic.ini"))
    config.set_main_option("script_location", str(HERE / "migrations"))
    script = ScriptDirectory.from_config(config)
    assert len(script.get_heads()) == 1
    assert len(script.get_bases()) == 1


def test_status_refuses_readable_client_data():
    status = Status(
        login="engine", owns_saa=True, can_create_in_saa=True, migration="abc",
        readable_client_tables=["perf.daily_valuation"],
    )
    assert not status.ok
    assert "REFUSED" in status.lines()[3]


def test_status_needs_the_schema():
    status = Status(login="engine", owns_saa=False, can_create_in_saa=False, migration=None)
    assert not status.ok
    assert "create-saa-login" in status.lines()[1]


def test_unknown_command_is_refused():
    with pytest.raises(SystemExit):
        main(["trade"])
