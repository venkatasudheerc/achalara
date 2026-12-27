"""The engine's login reaches only what it should, checked on Postgres."""
import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from saa.status import check

pytestmark = pytest.mark.postgres


@pytest.mark.parametrize("schema", ["public", "perf", "md"])
def test_cannot_read_outside_saa(engine_login, probes, schema):
    with engine_login.connect() as conn:
        with pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text(f"select * from {schema}.saa_probe"))


def test_owns_saa(engine_login):
    with engine_login.connect() as conn:
        conn.execute(text("create table saa.trial (figure int)"))
        conn.execute(text("insert into saa.trial values (1)"))
        assert conn.execute(text("select count(*) from saa.trial")).scalar_one() == 1
        conn.rollback()


@pytest.mark.parametrize(
    "statement",
    [
        "create table public.trial (figure int)",
        "create schema trial",
        "create role trial",
    ],
)
def test_cannot_create_elsewhere(engine_login, statement):
    with engine_login.connect() as conn:
        with pytest.raises(ProgrammingError, match="permission denied"):
            conn.execute(text(statement))


def test_status_passes(engine_login, probes):
    with engine_login.connect() as conn:
        status = check(conn)
    assert status.ok
    assert status.readable_client_tables == []


def test_status_fails_when_client_data_is_readable(admin, engine_login, probes):
    with engine_login.connect() as conn:
        login = conn.execute(text("select current_user")).scalar_one()
    with admin.begin() as conn:
        conn.execute(text(f"grant select on public.saa_probe to {login}"))
    try:
        with engine_login.connect() as conn:
            status = check(conn)
        assert not status.ok
        assert status.readable_client_tables == ["public.saa_probe"]
        assert any(line.startswith("REFUSED") for line in status.lines())
    finally:
        with admin.begin() as conn:
            conn.execute(text(f"revoke select on public.saa_probe from {login}"))
