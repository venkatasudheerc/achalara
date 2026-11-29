"""The Holdings view's cash and options lines (``account_balances``).

Both are the custodian's own figures from the account's last recorded day: cash
as reported, and options as what its securities total holds beyond the holdings
it listed. Holdings plus these is the custodian's total, and the rail's value.
"""
from datetime import date
from decimal import Decimal as D

import pytest

from app.models.account import Account
from app.models.perf import DailyHolding, DailyValuation
from app.models.sleeve import Sleeve
from tests.test_portal import _trade, maya, world  # noqa: F401  (fixtures)

PORTAL = "/api/v1/portal"
DAY = date(2026, 11, 3)
CALL = "ZZZ270115C00020000"


def _account(db, world, name):  # noqa: F811
    account = Account(client_id=world["maya"].id, name=name)
    db.add(account)
    db.flush()
    sleeve = Sleeve(account_id=account.id, strategy_id=world["growth"].id)
    db.add(sleeve)
    db.flush()
    return account, sleeve


def _day(db, account, securities, cash, day=DAY, basis="observed"):
    db.add(
        DailyValuation(
            account_id=account.id,
            as_of_date=day,
            securities_value=D(str(securities)),
            cash_value=None if cash is None else D(str(cash)),
            total_value=D(str(securities + (cash or 0))),
            flow_in=D(0),
            flow_out=D(0),
            return_factor=D(1),
            basis=basis,
        )
    )


def _holding(db, account, symbol, quantity, price, day=DAY):
    db.add(
        DailyHolding(
            account_id=account.id,
            as_of_date=day,
            symbol=symbol,
            quantity=D(str(quantity)),
            price=D(str(price)),
            market_value=D(str(quantity * price)),
        )
    )


def _balances(maya):  # noqa: F811
    held = maya.get(f"{PORTAL}/positions").json()
    return {b["account_id"]: b for b in held["account_balances"]}, held


def _rail(maya, account):  # noqa: F811
    accounts = maya.get(f"{PORTAL}/accounts").json()["accounts"]
    return next(a for a in accounts if a["id"] == account.id)


def test_options_are_what_the_securities_total_holds_beyond_the_listed_holdings(
    maya, db, world  # noqa: F811
):
    account, sleeve = _account(db, world, "Margin Brokerage")
    _trade(db, sleeve, date(2026, 9, 1), "BUY", 10, 90, "AAA")
    _trade(db, sleeve, date(2026, 9, 2), "BUY", 2, 150, CALL, "OPTION")
    _holding(db, account, "AAA", 10, 100)
    # 1,600 of securities: 1,000 of AAA listed, so 600 of options. Cash is
    # borrowed (a margin debit) and stays negative.
    _day(db, account, 1600, -200)
    db.commit()

    balances, held = _balances(maya)
    balance = balances[account.id]
    assert balance["as_of"] == DAY.isoformat()
    assert balance["cash_value"] == pytest.approx(-200)
    assert balance["options_value"] == pytest.approx(600)
    # Premiums paid for the open contracts: two contracts of 100 at 1.50.
    contract = next(
        p for p in held["positions"]
        if p["account_id"] == account.id and p["symbol"] == CALL
    )
    assert balance["options_cost"] == pytest.approx(contract["cost_basis"])
    # Holdings, options and cash add up to the custodian's total.
    assert _rail(maya, account)["value"] == pytest.approx(1400)


def test_a_difference_of_cents_is_rounding_not_options(maya, db, world):  # noqa: F811
    account, sleeve = _account(db, world, "Brokerage")
    _trade(db, sleeve, date(2026, 9, 1), "BUY", 10, 90, "AAA")
    _holding(db, account, "AAA", 10, 100)
    _day(db, account, 1000.40, 50)
    db.commit()

    balance = _balances(maya)[0][account.id]
    assert balance["options_value"] is None and balance["options_cost"] is None
    assert balance["cash_value"] == pytest.approx(50)


def test_a_rebuilt_day_gives_cash_but_never_an_options_figure(
    maya, db, world  # noqa: F811
):
    account, sleeve = _account(db, world, "Brokerage")
    _trade(db, sleeve, date(2026, 9, 1), "BUY", 2, 150, CALL, "OPTION")
    _day(db, account, 900, 75, basis="reconstructed")
    db.commit()

    balance = _balances(maya)[0][account.id]
    assert balance["cash_value"] == pytest.approx(75)
    assert balance["options_value"] is None and balance["options_cost"] is None


def test_an_account_with_no_record_has_no_line(maya, db, world):  # noqa: F811
    account, sleeve = _account(db, world, "New Brokerage")
    _trade(db, sleeve, date(2026, 9, 1), "BUY", 10, 90, "AAA")
    db.commit()

    assert account.id not in _balances(maya)[0]
