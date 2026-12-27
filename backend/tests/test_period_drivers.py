"""What drove a period's gain or loss: a short lead and the parts worth naming,
each with its amount and why. Every account, ticker and figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

import pytest

from app.models.cash_activity import CashActivity
from app.models.perf import DailyHolding, DailyPosition, DailyValuation
from app.models.trade import Trade
from app.services.performance_build_service import PerformanceBuildService
from app.services.period_drivers import PeriodDriversService, worth_explaining
from app.services.portal_service import PortalService
from tests.test_perf import _closes, _sleeve as _perf_sleeve, _trade as _perf_trade
from tests.test_perf import _account as _perf_account
from tests.test_tax_returns import _signed_in, family  # noqa: F401 - fixture
from tests.test_tax_year import _sleeve

NOV_30, DEC_15, DEC_31 = date(2026, 11, 30), date(2026, 12, 15), date(2026, 12, 31)


def _day(db, account, day, securities, cash, flow_in=0):
    db.add(DailyValuation(account_id=account.id, as_of_date=day, securities_value=D(securities),
                          cash_value=D(cash), total_value=D(securities) + D(cash), flow_in=D(flow_in),
                          flow_out=D(0), basis="observed"))


def _read(db, account, sleeve, day, symbol, quantity, price):
    """The rebuild's reading of a holding that day: shares from the trades."""
    db.add(DailyPosition(account_id=account.id, sleeve_id=sleeve.id, as_of_date=day, symbol=symbol,
                         quantity=D(quantity), price=D(price), priced=True))


def _recorded(db, account, sleeve, day, symbol, quantity, price):
    """The custodian's own record of a holding that day."""
    db.add(DailyHolding(account_id=account.id, sleeve_id=sleeve.id, as_of_date=day, symbol=symbol,
                        quantity=D(quantity), price=D(price), market_value=D(quantity) * D(price)))


@pytest.fixture
def month(db, family):
    """Pat's brokerage over December: XYZ fell from $60 to $52 on 100 shares
    (-$800), AAA rose from $40 to $44 on 50 (+$200), and $100 of dividends."""
    account = family["pat_brokerage"]
    sleeve = _sleeve(db, account)
    _day(db, account, date(2026, 11, 27), "8000", "1990")
    _day(db, account, NOV_30, "8000", "2000")
    _day(db, account, DEC_31, "7400", "2100")
    for day, xyz, aaa in ((NOV_30, "60", "40"), (DEC_31, "52", "44")):
        for put in (_read, _recorded):
            put(db, account, sleeve, day, "XYZ", "100", xyz)
            put(db, account, sleeve, day, "AAA", "50", aaa)
    db.add(CashActivity(sleeve_id=sleeve.id, activity_date=DEC_15, type="DIVIDEND", amount=D("100"),
                        external_id="c:div"))
    db.commit()
    return {"account": account, "sleeve": sleeve, **family}


def _drivers(db, family, start=date(2026, 12, 1), end=DEC_31):
    return PeriodDriversService(PortalService(db, family["pat"].id)).drivers(start, end)


def _line(found, label):
    return next(p for p in found["lines"] if p["label"] == label)


def test_a_month_names_what_moved_it_with_amounts_and_why(db, month):
    found = _drivers(db, month)
    assert found["gain"] == pytest.approx(-500) and found["available"]
    assert found["summary"] == "Mostly XYZ."
    assert [(p["label"], round(p["amount"]), p["why"]) for p in found["lines"]] == [
        ("XYZ", -800, "fell 13%"), ("AAA", 200, "rose 10%"), ("Dividends and interest", 100, ""),
    ]
    # The parts add up to the period's gain exactly.
    assert sum(d["amount"] for d in found["drivers"]) == pytest.approx(-500)


def test_a_delivery_the_custodian_shows_a_day_late_makes_no_money(db, month):
    # 50 more XYZ arrived on the opening day by a trade, but the custodian's
    # snapshot of that day lists only the old 100: the shares are the trades'.
    db.query(DailyPosition).filter(DailyPosition.symbol == "XYZ").update({"quantity": D("150")})
    _perf_trade(db, month["sleeve"], NOV_30, "BUY", 50, 60, "XYZ")
    db.query(DailyHolding).filter(DailyHolding.symbol == "XYZ", DailyHolding.as_of_date == DEC_31).update(
        {"quantity": D("150"), "market_value": D("7800")})
    db.query(DailyValuation).filter(DailyValuation.as_of_date == DEC_31).update(
        {"securities_value": D("10000"), "total_value": D("12100")})
    db.query(DailyValuation).filter(DailyValuation.as_of_date == NOV_30).update(
        {"securities_value": D("11000"), "total_value": D("13000")})
    db.commit()
    found = _drivers(db, month)
    # 150 shares from $60 to $52: a loss, never the gain the late snapshot would show.
    assert _line(found, "XYZ")["amount"] == pytest.approx(-1200)


def test_shares_delivered_by_an_assigned_put_are_said_so(db, month):
    db.add(Trade(sleeve_id=month["sleeve"].id, trade_date=DEC_15, symbol="XYZ261218P00055000", action="BUY",
                 quantity=D(1), price=D(0), commission=D(0), notes="Assignment: PUT XYZ $55", external_id="t:assigned"))
    _perf_trade(db, month["sleeve"], DEC_15, "BUY", 100, 55, "XYZ")
    db.query(DailyPosition).filter(DailyPosition.symbol == "XYZ", DailyPosition.as_of_date == DEC_31).update(
        {"quantity": D("200")})
    db.query(DailyValuation).filter(DailyValuation.as_of_date == DEC_31).update(
        {"securities_value": D("12600"), "cash_value": D("-3400"), "total_value": D("9200")})
    db.commit()
    xyz = next(d for d in _drivers(db, month)["drivers"] if d["label"] == "XYZ")
    assert xyz["why"] == "fell 13%; 100 delivered by assignment at $55.00"
    # The assigned contract is part of the shares' line, not a line of its own.
    assert not any(d["kind"] == "options" for d in _drivers(db, month)["drivers"])


def test_a_flat_period_is_not_explained(db, month):
    found = _drivers(db, month, NOV_30, NOV_30)  # +$10 on $9,990
    assert found["explain"] is False and found["summary"] is None and found["lines"] == []
    assert worth_explaining(10, 9990) is False and worth_explaining(-500, 10000) is True


def test_what_the_holdings_cannot_account_for_is_named(db, month):
    db.query(DailyValuation).filter(DailyValuation.as_of_date == DEC_31).update({"total_value": D("9200")})
    db.commit()
    untraced = _line(_drivers(db, month), "Not traced to a holding")
    assert untraced["amount"] == pytest.approx(-300)


def test_before_the_rebuild_has_read_the_holdings_it_says_so(db, month):
    # Neither the rebuild's reading nor the custodian's record for the opening day.
    db.query(DailyPosition).filter(DailyPosition.as_of_date == NOV_30).delete()
    db.query(DailyHolding).filter(DailyHolding.as_of_date == NOV_30).delete()
    db.commit()
    found = _drivers(db, month)
    assert found["available"] is False and "rebuild" in found["reason"]


def test_the_rebuild_keeps_its_daily_reading_of_each_holding(db):
    account = _perf_account(db)
    sleeve = _perf_sleeve(db, account)
    _perf_trade(db, sleeve, date(2025, 1, 6), "BUY", 10, 100)
    _perf_trade(db, sleeve, date(2025, 1, 8), "BUY", 5, 102)
    _closes(db, "ABC", date(2025, 1, 6), [100, 101, 102, 103])
    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 9))
    read = {(p.as_of_date, float(p.quantity)) for p in db.query(DailyPosition).filter(DailyPosition.symbol == "ABC")}
    assert (date(2025, 1, 7), 10.0) in read and (date(2025, 1, 9), 15.0) in read
    # Rebuilt again: the same rows, never twice.
    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 9))
    assert db.query(DailyPosition).filter(DailyPosition.symbol == "ABC").count() == len(read)


def test_the_route_and_the_period_rows(anon_client, db, month):
    browser = _signed_in("pat@example.com")
    answer = browser.get("/api/v1/portal/performance/drivers",
                         params={"start_date": "2026-12-01", "end_date": "2026-12-31"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["summary"] == "Mostly XYZ."
    rows = browser.get("/api/v1/portal/performance", params={"grain": "month"}).json()["periods"]
    december = next(r for r in rows if r["period_start"] >= "2026-12-01")
    assert december["explain"] is True


def test_an_account_whose_record_is_its_holdings_uses_the_custodians_shares(db, month):
    # A plan with no trades on file: nothing for the rebuild to read, the custodian's record stands in.
    db.query(DailyPosition).delete()
    db.commit()
    found = _drivers(db, month)
    assert found["available"] and _line(found, "XYZ")["amount"] == pytest.approx(-800)
