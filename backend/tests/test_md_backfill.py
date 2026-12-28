"""Older fund closes from Yahoo: kept, stored apart, and checked against Webull's."""
import gzip
import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from app.md import backfill
from app.md.backfill import BackfillService, check
from app.md.models import (
    JobRun,
    PriceAdjBackfill,
    PriceAdjBackfillCheck,
    PriceAdjDaily,
    Security,
    SecuritySymbol,
    SourceFile,
    TrackedFund,
)
from app.utils import yahoo_chart

NOW = datetime(2026, 12, 27, 23, 0, tzinfo=timezone.utc)
WEBULL_FROM = date(2021, 11, 9)


def _weekdays(start, end):
    day = start
    while day <= end:
        if day.weekday() < 5:
            yield day
        day += timedelta(days=1)


def _series(start=date(2015, 1, 2), end=date(2026, 12, 24)):
    """An invented fund: a gentle rise with a wobble, one close per weekday."""
    closes, level = {}, 50.0
    for i, day in enumerate(_weekdays(start, end)):
        level *= 1.0003 + (0.004 if i % 7 == 0 else -0.0006)
        closes[day] = level
    return closes


def _payload(closes):
    stamps = [
        int(datetime(d.year, d.month, d.day, 14, 30, tzinfo=timezone.utc).timestamp())
        for d in closes
    ]
    return {
        "chart": {
            "result": [
                {
                    "timestamp": stamps,
                    "indicators": {"adjclose": [{"adjclose": list(closes.values())}]},
                }
            ]
        }
    }


class FakeYahoo:
    def __init__(self, answers, fail=()):
        self.answers, self.fail, self.asked = answers, fail, []

    def __call__(self, symbol, start):
        self.asked.append((symbol, start))
        if symbol in self.fail:
            raise OSError("no answer")
        return _payload(self.answers[symbol])


def _fund(db, symbol="ZZBOND", webull=None):
    security = Security(name=f"Invented {symbol}", kind="etf")
    db.add(security)
    db.flush()
    db.add(SecuritySymbol(security_id=security.id, symbol=symbol))
    db.add(TrackedFund(security_id=security.id, asset_group="bond", added_on=date(2026, 1, 2)))
    for day, close in (webull or {}).items():
        db.add(
            PriceAdjDaily(
                security_id=security.id,
                price_date=day,
                adj_close=Decimal(f"{close:.6f}"),
                fetched_at=NOW,
            )
        )
    db.flush()
    return security.id


def _webull(closes, scale=2.0):
    """Webull's series: the same returns from WEBULL_FROM, at another scale."""
    return {d: c * scale for d, c in closes.items() if d >= WEBULL_FROM}


def _load(db, answers, **kwargs):
    return BackfillService(db, FakeYahoo(answers, **kwargs), sleep=lambda s: None).load(now=NOW)


def test_the_reader_takes_adjusted_closes_and_skips_empty_days():
    payload = _payload({date(2010, 6, 1): 10.0, date(2010, 6, 2): None, date(2010, 6, 3): 10.5})
    assert yahoo_chart.parse_adjusted(payload) == [
        (date(2010, 6, 1), Decimal("10.000000")),
        (date(2010, 6, 3), Decimal("10.500000")),
    ]
    assert yahoo_chart.parse_adjusted({"chart": {"result": []}}) == []


def test_a_load_keeps_the_answer_and_stores_the_closes_apart(db):
    closes = _series()
    security_id = _fund(db, webull=_webull(closes))
    (outcome,) = _load(db, {"ZZBOND": closes})
    assert outcome.closes == len(closes)
    stored = db.query(PriceAdjBackfill).filter_by(security_id=security_id).count()
    assert stored == len(closes)
    kept = db.query(SourceFile).filter_by(source="yahoo", name="ZZBOND").one()
    assert json.loads(gzip.decompress(kept.content))["chart"]["result"]
    assert kept.as_of == date(2026, 12, 24)
    # Webull's own rows are never touched.
    assert db.query(PriceAdjDaily).filter_by(security_id=security_id).count() == len(
        _webull(closes)
    )
    run = db.query(JobRun).filter_by(job=backfill.JOB).one()
    assert run.outcome == "ok" and run.requests == 1 and run.rows_written == len(closes)


def test_agreeing_series_wait_only_for_the_fund_company(db):
    closes = _series()
    security_id = _fund(db, webull=_webull(closes))
    (outcome,) = _load(db, {"ZZBOND": closes})
    result = outcome.check
    assert result.first_day == date(2015, 1, 2) and result.webull_from == WEBULL_FROM
    assert result.overlap_days > 1000
    assert result.days_apart_share == 0 and result.impossible_days == 0
    assert result.issuer == "not_run" and not result.joined
    assert result.note == "the fund company's yearly returns are not checked yet"
    # Where no fund company's figures exist, the price checks alone decide.
    result.issuer = "not_available"
    assert check(db, security_id, now=NOW).joined
    assert check(db, security_id, now=NOW).note == "all checks agree"


def test_series_that_drift_apart_are_not_joined(db):
    closes = _series()
    webull = _webull(closes)
    webull = {d: c * (1.00004 ** i) for i, (d, c) in enumerate(webull.items())}  # 1% a year more
    _fund(db, webull=webull)
    result = _load(db, {"ZZBOND": closes})[0].check
    assert result.year_gap > Decimal("0.0025")
    assert "annual return differs" in result.note
    assert not result.joined


def test_daily_returns_that_disagree_are_counted(db):
    closes = _series()
    webull = _webull(closes)
    for i, day in enumerate(sorted(webull)):
        if i % 20 == 0:
            webull[day] *= 1.01  # a spike on every twentieth day
    _fund(db, webull=webull)
    result = _load(db, {"ZZBOND": closes})[0].check
    assert result.days_apart_share > Decimal("0.01")
    assert "daily returns differ" in result.note


def test_an_impossible_move_or_a_long_gap_before_webull_is_named(db):
    closes = _series()
    jump = date(2012, 3, 15)
    early = {d: 30.0 for d in _weekdays(date(2012, 1, 2), date(2012, 3, 14))}
    early[jump] = 45.0  # +50% in a day
    gap_from = date(2013, 1, 2)
    early.update({d: 46.0 for d in _weekdays(gap_from, gap_from)})
    early.update({d: 46.0 for d in _weekdays(date(2013, 2, 1), date(2013, 2, 5))})
    yahoo = {**early, **closes}
    _fund(db, webull=_webull(closes))
    result = _load(db, {"ZZBOND": dict(sorted(yahoo.items()))})[0].check
    assert result.impossible_days >= 1 and "+50.0% on 2012-03-15" in result.note
    assert result.longest_gap > backfill.GAP_LIMIT and "weekdays with no close" in result.note
    assert not result.joined


def test_too_little_overlap_is_said(db):
    closes = _series(end=date(2021, 12, 31))
    _fund(db, webull=_webull(closes))
    result = _load(db, {"ZZBOND": closes})[0].check
    assert "days in common with Webull" in result.note and not result.joined


def test_a_fund_that_fails_or_is_unknown_does_not_stop_the_rest(db):
    closes = _series()
    _fund(db, "ZZONE", webull=_webull(closes))
    _fund(db, "ZZTWO", webull=_webull(closes))
    service = BackfillService(
        db, FakeYahoo({"ZZTWO": closes}, fail=("ZZONE",)), sleep=lambda s: None
    )
    outcomes = {o.symbol: o for o in service.load(["ZZONE", "ZZTWO", "ZZNONE"], now=NOW)}
    assert outcomes["ZZONE"].problem == "Yahoo did not answer"
    assert outcomes["ZZNONE"].problem == "not in market data"
    assert outcomes["ZZTWO"].check is not None


def test_a_second_load_replaces_the_first_and_check_only_fetches_nothing(db):
    closes = _series()
    security_id = _fund(db, webull=_webull(closes))
    _load(db, {"ZZBOND": closes})
    shorter = {d: c for d, c in closes.items() if d >= date(2018, 1, 2)}
    _load(db, {"ZZBOND": shorter})
    rows = db.query(PriceAdjBackfill).filter_by(security_id=security_id)
    assert rows.count() == len(shorter)
    fake = FakeYahoo({})
    outcomes = BackfillService(db, fake).check_only(now=NOW)
    assert [o.symbol for o in outcomes] == ["ZZBOND"] and fake.asked == []
    assert db.get(PriceAdjBackfillCheck, (security_id, "yahoo")).first_day == date(2018, 1, 2)
