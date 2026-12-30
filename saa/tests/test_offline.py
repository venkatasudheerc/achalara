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


def test_a_run_day_is_the_last_day_every_fund_has_a_close():
    from datetime import date
    from decimal import Decimal

    from saa.inputs import run_day

    closes = {
        "ZZA": [(date(2026, 12, 23), Decimal(1), "webull"), (date(2026, 12, 24), Decimal(1), "webull")],
        "ZZB": [(date(2026, 12, 23), Decimal(1), "webull")],
    }
    assert run_day(closes, None) == (date(2026, 12, 23), [])
    day, reasons = run_day({**closes, "ZZC": []}, None)
    assert reasons == ["ZZC: no prices in market data"]


def test_a_fund_that_stopped_updating_refuses_the_run():
    from datetime import date
    from decimal import Decimal

    from saa.inputs import run_day

    closes = {
        "ZZA": [(date(2026, 12, 24), Decimal(1), "webull")],
        "ZZOLD": [(date(2026, 12, 1), Decimal(1), "webull")],
    }
    day, reasons = run_day(closes, None)
    assert day == date(2026, 12, 24)
    assert len(reasons) == 1 and reasons[0].startswith("ZZOLD: its last close is 2026-12-01")
    day, reasons = run_day(closes, date(2026, 12, 24))
    assert reasons and "ZZOLD" in reasons[0]


def test_returns_come_from_the_closes_and_the_digest_is_stable():
    from datetime import date
    from decimal import Decimal

    from saa.inputs import daily_returns, digest
    from saa.policy import Rules

    closes = {"ZZA": [(date(2026, 1, 2), Decimal("100"), "yahoo"), (date(2026, 1, 5), Decimal("101"), "webull")]}
    returns = daily_returns(closes)
    assert returns == {"ZZA": [(date(2026, 1, 5), Decimal("0.0100000000"), "webull")]}
    rules = Rules("zz", 1, "someone", [], [], [])
    macro = [("ZZM", date(2025, 12, 1), Decimal("2.5"), date(2025, 12, 10))]
    first = digest(rules, date(2026, 1, 5), date(2026, 1, 6), returns, macro)
    assert first == digest(rules, date(2026, 1, 5), date(2026, 1, 6), returns, macro)
    assert first != digest(rules, date(2026, 1, 5), date(2026, 1, 7), returns, macro)
    changed = {"ZZA": [(date(2026, 1, 5), Decimal("0.0100000001"), "webull")]}
    assert digest(rules, date(2026, 1, 5), date(2026, 1, 6), changed, macro) != first
