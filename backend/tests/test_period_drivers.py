"""What drove a period's gain or loss, said in a sentence. Every account, ticker
and figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

import pytest

from app.models.cash_activity import CashActivity
from app.models.perf import DailyHolding, DailyValuation
from app.services.period_drivers import PeriodDriversService, worth_explaining
from app.services.portal_service import PortalService
from tests.test_tax_returns import _signed_in, family  # noqa: F401 - fixture
from tests.test_tax_year import _sleeve, _trade

NOV_30, DEC_15, DEC_31 = date(2026, 11, 30), date(2026, 12, 15), date(2026, 12, 31)


def _day(db, account, day, securities, cash, flow_in=0):
    db.add(DailyValuation(account_id=account.id, as_of_date=day, securities_value=D(securities),
                          cash_value=D(cash), total_value=D(securities) + D(cash), flow_in=D(flow_in),
                          flow_out=D(0), basis="observed"))


def _held(db, account, sleeve, day, symbol, quantity, price):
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
        _held(db, account, sleeve, day, "XYZ", "100", xyz)
        _held(db, account, sleeve, day, "AAA", "50", aaa)
    db.add(CashActivity(sleeve_id=sleeve.id, activity_date=DEC_15, type="DIVIDEND", amount=D("100"),
                        external_id="c:div"))
    db.commit()
    return {"account": account, "sleeve": sleeve, **family}


def _drivers(db, family, start, end):
    portal = PortalService(db, family["pat"].id)
    return PeriodDriversService(portal).drivers(start, end)


def test_a_month_is_said_in_one_sentence_naming_what_moved_it(db, month):
    found = _drivers(db, month, date(2026, 12, 1), DEC_31)
    assert found["gain"] == pytest.approx(-500)
    assert found["available"] and found["explain"]
    assert found["summary"] == (
        "Down $500.00, mostly from XYZ, which fell 13% (−$800.00). "
        "Partly offset by AAA, which rose 10% (+$200.00) and dividends and interest (+$100.00)."
    )
    # The parts add up to the period's gain exactly.
    assert sum(d["amount"] for d in found["drivers"]) == pytest.approx(-500)


def test_a_flat_period_is_not_explained(db, month):
    found = _drivers(db, month, NOV_30, NOV_30)  # +$10 on $9,990
    assert found["explain"] is False and found["summary"] is None
    assert worth_explaining(10, 9990) is False and worth_explaining(-500, 10000) is True


def test_a_sale_in_the_period_counts_what_it_brought_in(db, month):
    # AAA sold on Dec 15 for $43 a share instead of held to the end: +$150 on it.
    db.query(DailyHolding).filter(DailyHolding.symbol == "AAA", DailyHolding.as_of_date == DEC_31).delete()
    _trade(db, month["sleeve"], DEC_15, "SELL", "50", "43", "AAA")
    db.query(DailyValuation).filter(DailyValuation.as_of_date == DEC_31).update(
        {"securities_value": D("5200"), "cash_value": D("4250"), "total_value": D("9450")})
    db.commit()
    found = _drivers(db, month, date(2026, 12, 1), DEC_31)
    aaa = next(d for d in found["drivers"] if d["label"] == "AAA")
    assert aaa["amount"] == pytest.approx(150) and aaa["change_pct"] is None
    assert sum(d["amount"] for d in found["drivers"]) == pytest.approx(found["gain"])


def test_what_the_holdings_cannot_account_for_is_said(db, month):
    # $300 less on the last day than the holdings and cash show.
    db.query(DailyValuation).filter(DailyValuation.as_of_date == DEC_31).update({"total_value": D("9200")})
    db.commit()
    found = _drivers(db, month, date(2026, 12, 1), DEC_31)
    assert "−$300.00 not traced to a holding" in found["summary"]


def test_without_holdings_on_the_days_nothing_is_named(db, month):
    db.query(DailyHolding).filter(DailyHolding.as_of_date == NOV_30).delete()
    db.commit()
    found = _drivers(db, month, date(2026, 12, 1), DEC_31)
    assert found["available"] is False and found["summary"] is None
    assert "not recorded" in found["reason"]


def test_the_route_and_the_period_rows(anon_client, db, month):
    browser = _signed_in("pat@example.com")
    answer = browser.get("/api/v1/portal/performance/drivers",
                         params={"start_date": "2026-12-01", "end_date": "2026-12-31"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["summary"].startswith("Down $500.00")
    rows = browser.get("/api/v1/portal/performance", params={"grain": "month"}).json()["periods"]
    december = next(r for r in rows if r["period_start"] >= "2026-12-01")
    assert december["explain"] is True
