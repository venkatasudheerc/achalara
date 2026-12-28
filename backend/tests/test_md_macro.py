"""Macro series from FRED: every revision kept with the days it was known."""
import gzip
import json
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from app.md import macro
from app.md.config import settings
from app.md.macro import MacroService, Series
from app.md.models import JobRun, MacroSeries, MacroValueHist, SourceFile
from app.md.schedule import MD_JOBS
from app.md.worker import JOBS

FIRST_RUN = datetime(2026, 12, 1, 23, 0, tzinfo=timezone.utc)
LATER_RUN = datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def two_series(monkeypatch):
    monkeypatch.setattr(macro, "SERIES", [Series("ZZGDP", "growth"), Series("ZZRATE", "policy")])
    monkeypatch.setattr(settings, "fred_api_key", "invented-key")


def _obs(observed, known_from, known_to, value):
    return {"date": observed, "realtime_start": known_from, "realtime_end": known_to, "value": value}


class FakeFred:
    """FRED's answers for invented series: metadata and real-time observations."""

    def __init__(self, observations, fail=(), too_many=()):
        self.observations, self.fail, self.asked = observations, fail, []
        self.too_many = too_many

    def __call__(self, path, params):
        self.asked.append((path, dict(params)))
        code = params["series_id"]
        if code in self.fail:
            raise OSError("no answer")
        if path == "series":
            return {"seriess": [{"title": f"Invented {code}", "units": "Percent", "frequency_short": "Q", "seasonal_adjustment_short": "SA"}]}
        rows = self.observations[code]
        start = params["realtime_start"]
        end = params["realtime_end"]
        if path == "series/vintagedates":
            assert (start, end) == ("1776-07-04", "9999-12-31")  # always the whole list
            dates = sorted({o["realtime_start"] for o in rows})
            offset, limit = int(params["offset"]), int(params["limit"])
            return {"vintage_dates": dates[offset : offset + limit]}
        if code in self.too_many and (start, end) == ("1776-07-04", "9999-12-31"):
            raise OSError("400: more than 2000 vintage dates")
        offset, limit = int(params["offset"]), int(params["limit"])
        # FRED cuts each row's real-time period to the window asked for.
        window = [
            {**o, "realtime_start": max(o["realtime_start"], start), "realtime_end": min(o["realtime_end"], end)}
            for o in rows
            if o["realtime_end"] >= start and o["realtime_start"] <= end
        ]
        return {"count": len(window), "offset": offset, "observations": window[offset : offset + limit]}


def _service(db, fake):
    return MacroService(db, fake, sleep=lambda s: None)


def _rows(db, code):
    return [
        (r.observed, r.known_from, r.known_to, r.value)
        for r in db.query(MacroValueHist).filter_by(code=code).order_by(MacroValueHist.observed, MacroValueHist.known_from)
    ]


GDP = [
    # Q3 first read at 2.0 on 30 Oct, revised to 2.4 on 25 Nov
    _obs("2026-07-01", "2026-10-30", "2026-11-24", "2.0"),
    _obs("2026-07-01", "2026-11-25", "9999-12-31", "2.4"),
    _obs("2026-04-01", "2026-07-30", "9999-12-31", "1.1"),
    _obs("2026-01-01", "2026-04-29", "9999-12-31", "."),  # no value
]
RATE = [_obs("2026-11-30", "2026-12-01", "9999-12-31", "4.25")]


def test_without_a_key_the_job_is_skipped(db, monkeypatch):
    monkeypatch.setattr(settings, "fred_api_key", "")
    fake = FakeFred({})
    note = _service(db, fake).run(FIRST_RUN)
    assert "FRED_API_KEY is not set" in note and fake.asked == []
    assert db.query(JobRun).filter_by(job=macro.JOB).one().outcome == "skipped"


def test_a_first_run_keeps_every_revision_and_the_answers(db):
    fake = FakeFred({"ZZGDP": GDP, "ZZRATE": RATE})
    note = _service(db, fake).run(FIRST_RUN)
    assert note.startswith("2 of 2 series up to date")
    assert _rows(db, "ZZGDP") == [
        (date(2026, 4, 1), date(2026, 7, 30), None, Decimal("1.100000")),
        (date(2026, 7, 1), date(2026, 10, 30), date(2026, 11, 24), Decimal("2.000000")),
        (date(2026, 7, 1), date(2026, 11, 25), None, Decimal("2.400000")),
    ]
    series = db.get(MacroSeries, "ZZGDP")
    assert series.name == "Invented ZZGDP" and series.area == "growth" and series.frequency == "Q"
    assert series.first_observed == date(2026, 4, 1) and series.revisions_through == date(2026, 12, 1)
    first_ask = next(p for path, p in fake.asked if path == "series/observations")
    assert first_ask["realtime_start"] == "1776-07-04"
    kept = db.query(SourceFile).filter_by(source="fred", name="ZZGDP from 1776-07-04").one()
    answers = json.loads(gzip.decompress(kept.content))
    assert answers[0]["vintage_dates"] and answers[1]["observations"]
    run = db.query(JobRun).filter_by(job=macro.JOB).one()
    assert run.outcome == "ok" and run.requests == 6 and run.rows_written == 4


def test_a_later_run_adds_only_revisions_and_repeats_safely(db):
    fake = FakeFred({"ZZGDP": GDP, "ZZRATE": RATE})
    _service(db, fake).run(FIRST_RUN)
    revised = [
        GDP[0],
        _obs("2026-07-01", "2026-11-25", "2026-12-09", "2.4"),
        _obs("2026-07-01", "2026-12-10", "9999-12-31", "2.6"),  # a second revision
        GDP[2],
        _obs("2026-10-01", "2026-12-10", "9999-12-31", "1.8"),  # a new quarter
    ]
    fake = FakeFred({"ZZGDP": revised, "ZZRATE": RATE})
    _service(db, fake).run(LATER_RUN)
    asked = next(p for path, p in fake.asked if path == "series/observations")
    assert asked["realtime_start"] == "2026-11-24"  # a week before the last run
    expected = [
        (date(2026, 4, 1), date(2026, 7, 30), None, Decimal("1.100000")),
        (date(2026, 7, 1), date(2026, 10, 30), date(2026, 11, 24), Decimal("2.000000")),
        (date(2026, 7, 1), date(2026, 11, 25), date(2026, 12, 9), Decimal("2.400000")),
        (date(2026, 7, 1), date(2026, 12, 10), None, Decimal("2.600000")),
        (date(2026, 10, 1), date(2026, 12, 10), None, Decimal("1.800000")),
    ]
    assert _rows(db, "ZZGDP") == expected
    _service(db, FakeFred({"ZZGDP": revised, "ZZRATE": RATE})).run(LATER_RUN)
    assert _rows(db, "ZZGDP") == expected
    # The whole history read first is still kept beside the shorter read after it.
    names = {f.name for f in db.query(SourceFile).filter_by(source="fred")}
    assert {"ZZGDP from 1776-07-04", "ZZGDP from 2026-11-24"} <= names


def test_one_series_failing_does_not_stop_the_others_or_show_the_key(db, caplog):
    fake = FakeFred({"ZZRATE": RATE}, fail=("ZZGDP",))
    note = _service(db, fake).run(FIRST_RUN)
    assert note.startswith("1 of 2 series up to date") and "not read: ZZGDP" in note
    assert _rows(db, "ZZRATE") == [(date(2026, 11, 30), date(2026, 12, 1), None, Decimal("4.250000"))]
    assert "invented-key" not in note and "invented-key" not in caplog.text


def test_a_long_history_is_read_in_pages(db, monkeypatch):
    monkeypatch.setattr(macro, "PAGE", 2)
    rows = [_obs(f"2026-0{m}-01", "2026-11-01", "9999-12-31", str(m)) for m in range(1, 6)]
    fake = FakeFred({"ZZGDP": rows, "ZZRATE": RATE})
    _service(db, fake).run(FIRST_RUN)
    offsets = [p["offset"] for path, p in fake.asked if path == "series/observations" and p["series_id"] == "ZZGDP"]
    assert offsets == ["0", "2", "4"] and len(_rows(db, "ZZGDP")) == 5


def test_the_worker_runs_the_job_on_its_schedule():
    job = next(j for j in MD_JOBS if j.id == macro.JOB)
    assert job.id in JOBS
    fire = job.trigger().get_next_fire_time(None, datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc))
    assert fire.hour == 19 and fire.weekday() < 5


def test_a_daily_series_is_read_in_windows_of_vintages_that_join_up(db, monkeypatch):
    monkeypatch.setattr(macro, "VINTAGES", 2)
    # Five vintages of one value, then a revision: no row may break at a window's edge.
    rows = [
        _obs("2026-11-02", "2026-11-03", "2026-11-09", "4.10"),
        _obs("2026-11-03", "2026-11-04", "9999-12-31", "4.20"),
        _obs("2026-11-04", "2026-11-05", "9999-12-31", "4.30"),
        _obs("2026-11-05", "2026-11-06", "9999-12-31", "4.40"),
        _obs("2026-11-02", "2026-11-10", "9999-12-31", "4.15"),
    ]
    fake = FakeFred({"ZZGDP": rows, "ZZRATE": RATE}, too_many=("ZZGDP",))
    _service(db, fake).run(FIRST_RUN)
    windows = [
        (p["realtime_start"], p["realtime_end"])
        for path, p in fake.asked
        if path == "series/observations" and p["series_id"] == "ZZGDP"
    ]
    assert windows == [
        ("1776-07-04", "2026-11-04"),
        ("2026-11-05", "2026-11-09"),
        ("2026-11-10", "9999-12-31"),
    ]
    assert _rows(db, "ZZGDP") == [
        (date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 9), Decimal("4.100000")),
        (date(2026, 11, 2), date(2026, 11, 10), None, Decimal("4.150000")),
        (date(2026, 11, 3), date(2026, 11, 4), None, Decimal("4.200000")),
        (date(2026, 11, 4), date(2026, 11, 5), None, Decimal("4.300000")),
        (date(2026, 11, 5), date(2026, 11, 6), None, Decimal("4.400000")),
    ]
