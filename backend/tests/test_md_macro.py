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


def _answer(db, source, name, as_of):
    db.add(SourceFile(source=source, name=name, as_of=as_of, content=gzip.compress(b"[]"), sha256="0" * 64, rows=0, fetched_at=FIRST_RUN))
    db.commit()


def _kept(db):
    return {(f.source, f.name) for f in db.query(SourceFile)}


SPRING_RUN = datetime(2027, 3, 31, 23, 0, tzinfo=timezone.utc)  # 31 March: day 90 is 31 December


def test_a_first_whole_read_is_kept_for_good(db):
    fake = FakeFred({"ZZGDP": GDP, "ZZRATE": RATE})
    _service(db, fake).run(FIRST_RUN)  # 1 December, so 120 days before the run below
    _service(db, fake).run(SPRING_RUN)
    assert {("fred", "ZZGDP from 1776-07-04"), ("fred", "ZZRATE from 1776-07-04")} <= _kept(db)


def test_a_nightly_answer_is_removed_after_90_days_and_kept_until_then(db):
    fake = FakeFred({"ZZGDP": GDP, "ZZRATE": RATE})
    _service(db, fake).run(FIRST_RUN)
    _answer(db, "fred", "ZZGDP from 2026-12-23", date(2026, 12, 30))  # 91 days before: removed
    _answer(db, "fred", "ZZRATE from 2026-12-23", date(2026, 12, 30))  # removed
    _answer(db, "fred", "ZZGDP from 2026-12-24", date(2026, 12, 31))  # 90 days before: kept
    note = _service(db, fake).run(SPRING_RUN)
    assert note.endswith("; 2 answers older than 90 days removed")
    kept = _kept(db)
    assert ("fred", "ZZGDP from 2026-12-23") not in kept and ("fred", "ZZRATE from 2026-12-23") not in kept
    assert ("fred", "ZZGDP from 2026-12-24") in kept
    assert ("fred", "ZZGDP from 2026-11-24") in kept  # the run's own answers
    # A second run the same day removes nothing more, and says nothing about it.
    assert "removed" not in _service(db, fake).run(SPRING_RUN)


def test_a_series_that_failed_keeps_its_files(db):
    _service(db, FakeFred({"ZZGDP": GDP, "ZZRATE": RATE})).run(FIRST_RUN)
    _answer(db, "fred", "ZZGDP from 2026-12-23", date(2026, 12, 30))
    _answer(db, "fred", "ZZRATE from 2026-12-23", date(2026, 12, 30))
    note = _service(db, FakeFred({"ZZRATE": RATE}, fail=("ZZGDP",))).run(SPRING_RUN)
    assert "not read: ZZGDP" in note and note.endswith("; 1 answers older than 90 days removed")
    kept = _kept(db)
    assert ("fred", "ZZGDP from 2026-12-23") in kept  # failed: every file stays
    assert ("fred", "ZZRATE from 2026-12-23") not in kept  # read: its old answer goes


def test_other_sources_and_the_series_themselves_are_untouched(db):
    fake = FakeFred({"ZZGDP": GDP, "ZZRATE": RATE})
    _service(db, fake).run(FIRST_RUN)
    _answer(db, "shiller", "ie_data", date(2026, 6, 1))
    _answer(db, "yahoo", "XYZ", date(2026, 6, 1))
    values = _rows(db, "ZZGDP") + _rows(db, "ZZRATE")
    _answer(db, "fred", "ZZGDP from 2026-12-23", date(2026, 12, 30))
    _service(db, fake).run(SPRING_RUN)
    assert {("shiller", "ie_data"), ("yahoo", "XYZ")} <= _kept(db)
    assert _rows(db, "ZZGDP") + _rows(db, "ZZRATE") == values
    assert {s.code for s in db.query(MacroSeries)} == {"ZZGDP", "ZZRATE"}


def test_system_status_keeps_the_day_each_series_was_read(db):
    fake = FakeFred({"ZZGDP": GDP, "ZZRATE": RATE})
    _service(db, fake).run(FIRST_RUN)
    _answer(db, "fred", "ZZGDP from 2026-12-23", date(2026, 12, 30))
    _service(db, fake).run(SPRING_RUN)
    assert all(s.revisions_through == date(2027, 3, 31) for s in db.query(MacroSeries))
    assert macro.stale_series(db, SPRING_RUN) == []
    # Five market days on (Good Friday, 26 March, is before), both series are named with that day.
    later = datetime(2027, 4, 7, 23, 0, tzinfo=timezone.utc)
    assert macro.stale_series(db, later) == [("ZZGDP", date(2027, 3, 31)), ("ZZRATE", date(2027, 3, 31))]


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


# How old a series' last read is, on System status. FIRST_RUN is Tuesday 1 December (New York).
FOUR_DAYS_ON = datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc)  # Monday: 2, 3, 4 and 7 December
FIVE_DAYS_ON = datetime(2026, 12, 8, 23, 0, tzinfo=timezone.utc)


class BadKey:
    """FRED refusing a key: every request answered 400."""

    def __call__(self, path, params):
        import urllib.error

        raise urllib.error.HTTPError("https://fred.invalid/", 400, "Bad Request", {}, None)


def _first_run(db):
    _service(db, FakeFred({"ZZGDP": GDP, "ZZRATE": RATE})).run(FIRST_RUN)


def test_nothing_is_said_when_no_series_was_ever_read(db):
    assert macro.stale_series(db, FIVE_DAYS_ON) == []
    _service(db, BadKey()).run(FIRST_RUN)  # a bad key from the start: still nothing on file
    assert macro.stale_series(db, FIVE_DAYS_ON) == []


def test_a_bad_key_names_every_series_once_four_market_days_pass(db):
    _first_run(db)
    _service(db, BadKey()).run(FOUR_DAYS_ON)
    assert db.query(JobRun).filter_by(job=macro.JOB).order_by(JobRun.id.desc()).first().outcome == "ok"
    assert macro.stale_series(db, FOUR_DAYS_ON) == []
    _service(db, BadKey()).run(FIVE_DAYS_ON)
    stale = macro.stale_series(db, FIVE_DAYS_ON)
    assert stale == [("ZZGDP", date(2026, 12, 1)), ("ZZRATE", date(2026, 12, 1))]
    assert macro.describe_stale_series(stale) == (
        "Macro series from FRED not read for more than 4 market days: ZZGDP (last read 2026-12-01), "
        "ZZRATE (last read 2026-12-01). Check FRED_API_KEY and the market-data worker's log."
    )


def test_a_missing_key_names_every_series_too(db, monkeypatch):
    _first_run(db)
    monkeypatch.setattr(settings, "fred_api_key", "")
    _service(db, FakeFred({})).run(FIVE_DAYS_ON)  # skipped
    assert [code for code, _ in macro.stale_series(db, FIVE_DAYS_ON)] == ["ZZGDP", "ZZRATE"]


def test_one_failing_series_is_named_alone_and_its_line_does_not_change_by_the_day(db):
    _first_run(db)
    for run in (FOUR_DAYS_ON, FIVE_DAYS_ON):
        _service(db, FakeFred({"ZZGDP": GDP, "ZZRATE": RATE}, fail=("ZZRATE",))).run(run)
    stale = macro.stale_series(db, FIVE_DAYS_ON)
    assert stale == [("ZZRATE", date(2026, 12, 1))]
    a_day_later = macro.stale_series(db, datetime(2026, 12, 9, 23, 0, tzinfo=timezone.utc))
    assert macro.describe_stale_series(a_day_later) == macro.describe_stale_series(stale)


def test_a_holiday_is_not_a_market_day(db):
    # Read on Friday 20 November (New York); Thanksgiving, the 26th, is not counted.
    _service(db, FakeFred({"ZZGDP": GDP, "ZZRATE": RATE})).run(datetime(2026, 11, 20, 23, 0, tzinfo=timezone.utc))
    assert macro.stale_series(db, datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc)) == []  # 23, 24, 25, 27
    assert len(macro.stale_series(db, datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc))) == 2
