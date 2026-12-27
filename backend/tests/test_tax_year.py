"""The Tax page's "This year so far": the accounts on the viewer's return, read the
custodian's way. Every name, account and figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

import pytest

from app.models.cash_activity import CashActivity
from app.models.sleeve import Sleeve
from app.models.strategy import Strategy
from app.models.trade import Trade
from app.services import tax_year_service
from app.services.tax_return_service import TaxReturnService
from app.services.tax_year_service import TaxYearService
from tests.test_tax_returns import YEAR, _signed_in, family  # noqa: F401 - fixture


def _sleeve(db, account):
    strategy = db.query(Strategy).filter(Strategy.name == "Stocks").first()
    if strategy is None:
        strategy = Strategy(name="Stocks")
        db.add(strategy)
        db.flush()
    sleeve = Sleeve(account_id=account.id, strategy_id=strategy.id, accounting_method="FIFO")
    db.add(sleeve)
    db.flush()
    return sleeve


def _trade(db, sleeve, day, action, qty, price, symbol="XYZ"):
    db.add(Trade(sleeve_id=sleeve.id, trade_date=day, symbol=symbol, action=action,
                 quantity=D(qty), price=D(price), commission=D(0),
                 external_id=f"t:{sleeve.id}:{symbol}:{day}:{action}"))


def _cash(db, sleeve, day, kind, amount, tax_kind):
    db.add(CashActivity(sleeve_id=sleeve.id, activity_date=day, type=kind, amount=D(amount),
                        tax_kind=tax_kind, external_id=f"c:{sleeve.id}:{day}:{amount}:{tax_kind}"))


@pytest.fixture
def records(db, family):
    """Pat's brokerage: a long-term gain and a short-term loss in 2026, a sale in
    2025, and the year's income. Pat's Roth and Sam's shared account have sales
    and dividends too, which are on no return of Pat's."""
    brokerage = _sleeve(db, family["pat_brokerage"])
    _trade(db, brokerage, date(2024, 3, 1), "BUY", "10", "10")
    _trade(db, brokerage, date(2026, 4, 1), "SELL", "10", "15")  # long-term +50
    _trade(db, brokerage, date(2025, 1, 6), "BUY", "5", "8", "AAA")
    _trade(db, brokerage, date(2025, 2, 6), "SELL", "5", "9", "AAA")  # 2025: not this year
    _trade(db, brokerage, date(2026, 1, 5), "BUY", "4", "20", "BBB")
    _trade(db, brokerage, date(2026, 2, 5), "SELL", "4", "15", "BBB")  # short-term -20
    _cash(db, brokerage, date(2026, 3, 1), "DIVIDEND", "12.00", "qualified")
    _cash(db, brokerage, date(2026, 6, 1), "DIVIDEND", "5.00", "cap_gain_lt")
    _cash(db, brokerage, date(2026, 6, 2), "DIVIDEND", "3.00", None)  # stored before the kind was kept
    _cash(db, brokerage, date(2026, 6, 3), "DIVIDEND", "4.00", "return_of_capital")
    _cash(db, brokerage, date(2026, 7, 1), "INTEREST", "2.00", "interest")
    _cash(db, brokerage, date(2026, 7, 2), "WITHHOLDING", "-1.00", "foreign_tax")
    _cash(db, brokerage, date(2026, 7, 3), "CONTRIBUTION", "500.00", None)  # money in: no form
    _cash(db, brokerage, date(2025, 12, 1), "DIVIDEND", "9.00", "qualified")  # last year

    roth = _sleeve(db, family["pat_roth"])
    _trade(db, roth, date(2026, 1, 5), "BUY", "1", "100", "CCC")
    _trade(db, roth, date(2026, 2, 5), "SELL", "1", "300", "CCC")
    _cash(db, roth, date(2026, 3, 1), "DIVIDEND", "100.00", "qualified")
    shared = _sleeve(db, family["sam_shared"])
    _cash(db, shared, date(2026, 3, 1), "DIVIDEND", "70.00", "qualified")
    db.commit()
    return family


def _so_far(db, client):
    return TaxYearService(db, client.id).so_far(YEAR, today=date(2026, 12, 20))


def test_the_year_reads_the_viewers_own_taxable_accounts_the_custodians_way(db, records):
    year = _so_far(db, records["pat"])
    assert year["sales"]["count"] == 2
    assert year["sales"]["long_term"] == pytest.approx(50)
    assert year["sales"]["short_term"] == pytest.approx(-20)
    income = year["income"]
    assert income["qualified_dividends"] == pytest.approx(12)  # Roth and Sam's 70 are not Pat's
    assert income["capital_gain_distributions"] == pytest.approx(5)
    assert income["dividends_unsplit"] == pytest.approx(3)
    assert income["kind_not_recorded"] == 1
    assert income["return_of_capital"] == pytest.approx(4)  # kept apart, not income
    assert income["interest"] == pytest.approx(2)
    assert income["tax_withheld"] == pytest.approx(-1)
    assert (year["through"], year["year_over"], year["left_out"]) == (date(2026, 12, 20), False, 0)
    assert all(a["account_id"] != records["pat_roth"].id for a in year["accounts"])


def test_an_incomplete_record_is_listed_and_left_out_of_the_totals(db, records, monkeypatch):
    def health(db, account, today=None):
        state = "incomplete" if account.id == records["pat_brokerage"].id else "complete"
        return {"state": state, "download_from": date(2026, 5, 1) if state == "incomplete" else None}

    monkeypatch.setattr(tax_year_service, "account_health", health)
    year = _so_far(db, records["pat"])
    assert year["left_out"] == 1
    assert year["sales"]["count"] == 0 and year["income"]["qualified_dividends"] == 0
    row = next(a for a in year["accounts"] if a["account_id"] == records["pat_brokerage"].id)
    assert (row["counted"], row["download_from"], row["sales"]["count"]) == (False, date(2026, 5, 1), 2)


def test_a_joint_return_reads_both_spouses_accounts_shared_or_not(db, records):
    pat, sam, users = records["pat"], records["sam"], records["users"]
    private = _sleeve(db, records["sam_private"])
    _cash(db, private, date(2026, 5, 1), "DIVIDEND", "8.00", "qualified")
    db.commit()
    joint = TaxReturnService(db, pat.id).propose(users["pat"], YEAR, sam.id)
    TaxReturnService(db, sam.id).confirm(users["sam"], joint.id)
    year = _so_far(db, pat)
    # Pat's 12, Sam's shared account's 70 and Sam's private account's 8.
    assert year["income"]["qualified_dividends"] == pytest.approx(90)
    assert year["hidden"] == 0
    row = next(a for a in year["accounts"] if a["account_id"] == records["sam_private"].id)
    assert (row["account_name"], row["owner"]) == ("Sam Trading", "Sam")
    mine = next(a for a in year["accounts"] if a["account_id"] == records["pat_brokerage"].id)
    assert mine["owner"] is None


def test_the_route_answers_the_signed_in_client(anon_client, db, records):
    browser = _signed_in("pat@example.com")
    answer = browser.get("/api/v1/portal/tax/so-far", params={"year": YEAR})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["sales"]["count"] == 2 and body["hidden"] == 0
    assert browser.get("/api/v1/portal/tax/so-far").status_code == 422  # a year is needed
