"""Shiller's S&P data: found from its page, kept, and stored as macro series."""
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app.md import shiller
from app.md.models import JobRun, MacroSeries, MacroValueHist, SourceFile
from app.md.schedule import MD_JOBS
from app.md.worker import JOBS

NOW = datetime(2026, 12, 28, 23, 0, tzinfo=timezone.utc)
PAGE = b'<a href="https://img.example/blobby/downloads/x/ie_data.xls?ver=17">Download</a>'


def test_months_are_read_from_shillers_decimals():
    assert shiller.month(1871.01) == date(1871, 1, 1)
    assert shiller.month(2026.1) == date(2026, 10, 1)
    assert shiller.month(2026.11) == date(2026, 11, 1)
    assert shiller.month("Date") is None and shiller.month(2026.13) is None


def test_the_files_address_comes_from_the_page():
    assert shiller.file_address(PAGE) == "https://img.example/blobby/downloads/x/ie_data.xls?ver=17"
    with pytest.raises(ValueError):
        shiller.file_address(b"<p>moved</p>")


def _values(cape):
    months = {date(1900 + i // 12, i % 12 + 1, 1): Decimal(i + 1) for i in range(1200)}
    return {code: dict(months) for code in shiller.SERIES} | {"SHILLER_CAPE": {date(2026, 11, 1): Decimal(cape)}}


def test_a_run_keeps_the_file_and_a_changed_month_is_a_revision(db, monkeypatch):
    asked = []

    def fetch(url):
        asked.append(url)
        return PAGE if url == shiller.PAGE else b"file bytes"

    monkeypatch.setattr(shiller, "read", lambda content: _values("38.33"))
    shiller.run_shiller(db, fetch, NOW)
    assert asked == [shiller.PAGE, "https://img.example/blobby/downloads/x/ie_data.xls?ver=17"]
    assert db.query(SourceFile).filter_by(source="shiller", name="ie_data").one().rows == 1200
    assert db.get(MacroSeries, "SHILLER_CAPE").area == "valuation"
    monkeypatch.setattr(shiller, "read", lambda content: _values("38.90"))
    later = datetime(2027, 1, 6, 23, 0, tzinfo=timezone.utc)
    shiller.run_shiller(db, fetch, later)
    rows = db.query(MacroValueHist).filter_by(code="SHILLER_CAPE").order_by(MacroValueHist.known_from).all()
    assert [(r.value, r.known_from, r.known_to) for r in rows] == [
        (Decimal("38.330000"), date(2026, 12, 28), date(2027, 1, 5)),
        (Decimal("38.900000"), date(2027, 1, 6), None),
    ]


def test_a_short_file_is_not_applied(db, monkeypatch):
    monkeypatch.setattr(shiller, "read", lambda content: {code: {date(2026, 1, 1): Decimal(1)} for code in shiller.SERIES})
    note = shiller.run_shiller(db, lambda url: PAGE if url == shiller.PAGE else b"x", NOW)
    assert note == "the file holds only 1 months; not applied"
    assert db.query(MacroValueHist).count() == 0
    assert db.query(JobRun).filter_by(job=shiller.JOB).one().outcome == "failed"


def test_the_worker_runs_it_monthly():
    job = next(j for j in MD_JOBS if j.id == shiller.JOB)
    assert job.id in JOBS
    fire = job.trigger().get_next_fire_time(None, datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc))
    assert fire.day == 6 and fire.month == 1


def test_a_run_at_two_utc_is_known_from_new_yorks_day(db, monkeypatch):
    # 02:00 UTC on 29 December is 9:00 PM on the 28th in New York: the figures are known from the 28th.
    monkeypatch.setattr(shiller, "read", lambda content: _values("38.33"))
    shiller.run_shiller(db, lambda url: PAGE if url == shiller.PAGE else b"file bytes", datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc))
    row = db.query(MacroValueHist).filter_by(code="SHILLER_CAPE").one()
    assert row.known_from == date(2026, 12, 28)
    assert db.query(SourceFile).filter_by(source="shiller", name="ie_data").one().as_of == date(2026, 12, 28)
