"""How the asset classes have moved together. Every price here is invented."""
import math
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.md import asset_classes
from app.md.models import (
    PriceAdjBackfill,
    PriceAdjBackfillCheck,
    PriceAdjDaily,
    Security,
    SecuritySymbol,
    TrackedFund,
)

TODAY = date(2026, 12, 15)
STAMP = datetime(2026, 12, 15)


def _month_ends(first_year, first_month, count):
    """The last day of ``count`` months, oldest first."""
    out = []
    year, month = first_year, first_month
    for _ in range(count):
        nxt = date(year + (month == 12), month % 12 + 1, 1)
        out.append(nxt - timedelta(days=1))
        year, month = nxt.year, nxt.month
    return out


def _closes(days, returns, start=100.0):
    closes, level = [], start
    for day, ret in zip(days, [0.0] + returns):
        level *= 1 + ret
        closes.append((day, level))
    return closes


def _fund(db, symbol, closes, older=None, joined=True):
    security = Security(name=f"Invented {symbol}", kind="etf")
    db.add(security)
    db.flush()
    db.add(SecuritySymbol(security_id=security.id, symbol=symbol))
    db.add(TrackedFund(security_id=security.id, asset_group="invented", added_on=TODAY))
    for day, close in closes:
        db.add(PriceAdjDaily(security_id=security.id, price_date=day, adj_close=Decimal(f"{close:.6f}"), fetched_at=STAMP))
    if older:
        db.add(
            PriceAdjBackfillCheck(
                security_id=security.id, source="yahoo", checked_at=STAMP, joined=joined,
                overlap_days=1, impossible_days=0, issuer="agrees",
            )
        )
        for day, close in older:
            db.add(PriceAdjBackfill(security_id=security.id, source="yahoo", price_date=day, adj_close=Decimal(f"{close:.6f}"), fetched_at=STAMP))
    db.flush()


def _wave(n, size=0.03):
    return [size * math.sin(k * 1.3) for k in range(n)]


def test_classes_that_move_together_and_apart(db):
    days = _month_ends(2023, 1, 47)  # Jan 2023 to Nov 2026, 46 returns
    stocks = _wave(46)
    _fund(db, "SPY", _closes(days, stocks))
    _fund(db, "TLT", _closes(days, [-r for r in stocks]))
    _fund(db, "IWM", _closes(days, [r * 1.5 for r in stocks]))
    out = asset_classes.correlations(db, today=TODAY)
    index = {c["symbol"]: k for k, c in enumerate(out["classes"])}
    matrix = out["matrix"]
    assert matrix[index["SPY"]][index["IWM"]] == pytest.approx(1.0)
    assert matrix[index["SPY"]][index["TLT"]] == pytest.approx(-1.0)
    assert out["months"] == 46 and out["first_month"] == "2023-02" and out["last_month"] == "2026-11"
    assert [c["symbol"] for c in out["classes"]] == ["SPY", "IWM", "TLT"]  # in the list's order
    assert any("Not on file" in n and "GLD" in n for n in out["notes"])
    stocks_bonds = next(p for p in out["between"] if (p["a"], p["b"]) == ("stocks", "bonds"))
    assert stocks_bonds["average"] == pytest.approx(-1.0)
    spy = out["classes"][index["SPY"]]
    assert spy["family"] == "stocks" and spy["label"] == "US large cap" and spy["volatility"] > 0


def test_the_last_three_years_are_the_latest_36_months(db):
    days = _month_ends(2020, 1, 83)
    _fund(db, "SPY", _closes(days, _wave(82)))
    _fund(db, "TLT", _closes(days, _wave(82, 0.02)[::-1]))
    out = asset_classes.correlations(db, period="3y", today=TODAY)
    assert out["months"] == 36 and out["first_month"] == "2023-12" and out["last_month"] == "2026-11"


def test_older_closes_join_only_where_their_checks_passed(db):
    days = _month_ends(2018, 1, 107)
    returns = _wave(106)
    closes = _closes(days, returns)
    split = 60  # Webull from the 61st month end; older closes at another scale before it
    older = [(d, c / 4) for d, c in closes[: split + 1]]
    _fund(db, "SPY", closes[split:], older=older)
    _fund(db, "TLT", closes[split:], older=older, joined=False)
    _fund(db, "GLD", closes)  # Webull's own, all the way back
    out = asset_classes.correlations(db, today=TODAY)
    first = {c["symbol"]: c["first_month"] for c in out["classes"]}
    assert first["SPY"] == "2018-02" and first["GLD"] == "2018-02"
    assert first["TLT"] == closes[split + 1][0].strftime("%Y-%m")  # not joined: Webull's only
    # Scaled to meet Webull's, the joined history gives the same returns as one series would.
    spy = asset_classes._monthly(db, "SPY", TODAY)
    gld = asset_classes._monthly(db, "GLD", TODAY)
    assert spy == pytest.approx(gld, abs=1e-6)  # closes are stored to six places


def test_fewer_than_a_year_of_months_is_not_answered(client, db):
    days = _month_ends(2026, 1, 8)
    _fund(db, "SPY", _closes(days, _wave(7)))
    _fund(db, "TLT", _closes(days, _wave(7, 0.01)))
    assert client.get("/api/v1/research/asset-classes").status_code == 404
    assert client.get("/api/v1/research/asset-classes?period=5y").status_code == 422


def test_stocks_and_treasuries_over_rolling_three_years(client, db):
    days = _month_ends(2020, 1, 83)
    stocks = _wave(82)
    _fund(db, "SPY", _closes(days, stocks))
    _fund(db, "TLT", _closes(days, [-r for r in stocks]))
    body = client.get("/api/v1/research/stocks-and-treasuries").json()
    assert body["window_months"] == 36 and body["basis"] == "total"
    assert len(body["points"]) == 82 - 36 + 1
    assert body["points"][0]["month"] == "2023-01" and body["points"][-1]["month"] == "2026-11"
    assert all(p["correlation"] == pytest.approx(-1.0) for p in body["points"])


def test_the_route_answers_in_the_documented_shape(client, db):
    days = _month_ends(2023, 1, 47)
    _fund(db, "SPY", _closes(days, _wave(46)))
    _fund(db, "TLT", _closes(days, _wave(46, 0.02)[::-1]))
    body = client.get("/api/v1/research/asset-classes").json()
    assert body["period"] == "all" and body["basis"] == "total"
    assert [f["label"] for f in body["families"]] == ["Stocks", "Bonds"]
    assert len(body["matrix"]) == 2 and body["matrix"][0][0] == pytest.approx(1.0)


def _weekdays(first, last):
    days, day = [], first
    while day <= last:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def test_a_short_window_reads_daily_returns_on_the_days_every_fund_has(db):
    days = _weekdays(date(2026, 6, 1), date(2026, 12, 11))
    moves = _wave(len(days) - 1, size=0.01)
    _fund(db, "SPY", _closes(days, moves))
    _fund(db, "TLT", _closes(days, [-r for r in moves]))
    # A day one fund lacks is a day no return is read on, for every fund.
    gld_days = [d for d in days if d != date(2026, 11, 20)]
    _fund(db, "GLD", [c for c in _closes(days, [r * 2 for r in moves]) if c[0] in gld_days])
    out = asset_classes.correlations(db, period="3m", today=TODAY)
    assert out["frequency"] == "daily" and out["months"] == 3
    assert out["end"] == "2026-12-11" and out["start"] == "2026-09-14"
    expected = len([d for d in gld_days if date(2026, 9, 11) < d <= date(2026, 12, 11)])
    assert out["observations"] == expected
    assert out["chance_band"] == asset_classes.chance_band(expected)
    index = {c["symbol"]: k for k, c in enumerate(out["classes"])}
    assert out["matrix"][index["SPY"]][index["TLT"]] == pytest.approx(-1.0, abs=1e-3)
    spy = out["classes"][index["SPY"]]
    assert spy["annual_return"] is None and spy["period_return"] != 0
    assert any("daily total returns" in n for n in out["notes"])


def test_a_monthly_window_gives_a_yearly_return_and_its_chance_band(db):
    days = _month_ends(2023, 1, 47)
    _fund(db, "SPY", _closes(days, _wave(46)))
    _fund(db, "TLT", _closes(days, [r / 2 for r in _wave(46)]))
    out = asset_classes.correlations(db, period="3y", today=TODAY)
    assert out["frequency"] == "monthly" and out["observations"] == 36
    assert out["chance_band"] == pytest.approx(0.33, abs=0.01)
    assert all(c["annual_return"] is not None for c in out["classes"])


def test_fewer_than_fifteen_common_days_is_not_answered(db):
    days = _weekdays(date(2026, 12, 1), date(2026, 12, 11))
    _fund(db, "SPY", _closes(days, _wave(len(days) - 1, size=0.01)))
    _fund(db, "TLT", _closes(days, _wave(len(days) - 1, size=0.02)))
    with pytest.raises(asset_classes.perf.UnknownSubject):
        asset_classes.correlations(db, period="1m", today=TODAY)


def test_a_fund_whose_closes_miss_dividends_is_named_for_the_years_in_the_period(db):
    days = _month_ends(2023, 1, 47)  # Jan 2023 to Nov 2026
    stocks = _wave(46)
    _fund(db, "SPY", _closes(days, stocks))
    _fund(db, "TLT", _closes(days, [-r for r in stocks]))
    _fund(db, "HYG", _closes(days, [r / 2 for r in stocks]))
    hyg = db.query(SecuritySymbol).filter_by(symbol="HYG").one().security_id
    db.add(PriceAdjBackfillCheck(
        security_id=hyg, source="yahoo", checked_at=STAMP, joined=True, overlap_days=1,
        impossible_days=0, issuer="agrees", webull_off_years="2021,2023,2024",
    ))
    db.flush()
    everything = asset_classes.correlations(db, today=TODAY)
    by_symbol = {c["symbol"]: c for c in everything["classes"]}
    assert by_symbol["HYG"]["dividends_missed"] == [2023, 2024]  # 2021 is before the period
    assert by_symbol["SPY"]["dividends_missed"] == []
    assert any("Returns known to be low: HYG (2023, 2024)" in n for n in everything["notes"])
    # Over the last month, none of those years is in the period: nothing is said.
    recent = asset_classes._dividends_missed(db, "HYG", date(2026, 11, 1), date(2026, 11, 30))
    assert recent == []
    assert asset_classes._dividends_missed(db, "SPY", date(2023, 1, 1), date(2026, 11, 30)) == []
