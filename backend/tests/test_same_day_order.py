"""A day's trades in the order the brokerage took them, set by hand.

No source gives a time of day, so two purchases of one day are read in the order
they were stored unless a person records the brokerage's order. Every account,
ticker and figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

import pytest

from app import cli
from app.models.account import Account
from app.models.client import Client
from app.models.sleeve import Sleeve
from app.models.strategy import Strategy
from app.models.trade import Trade
from app.services import same_day_order
from app.services.portfolio_calculation import PortfolioCalculationService


@pytest.fixture
def sleeve(db):
    owner = Client(name="Pat Example", email="pat@example.com")
    db.add(owner)
    db.flush()
    account = Account(client_id=owner.id, name="Brokerage", last_four="0002")
    strategy = Strategy(name="Stocks")
    db.add_all([account, strategy])
    db.flush()
    sleeve = Sleeve(account_id=account.id, strategy_id=strategy.id, accounting_method="FIFO")
    db.add(sleeve)
    db.commit()
    return sleeve


def _trade(db, sleeve, day, action, qty, price, trade_id=None):
    trade = Trade(
        sleeve_id=sleeve.id, trade_date=date.fromisoformat(day), symbol="XYZ", action=action,
        quantity=D(qty), price=D(price), commission=D(0),
    )
    if trade_id:
        trade.id = trade_id
    db.add(trade)
    db.commit()
    return trade


def _closed(db, sleeve):
    closed = PortfolioCalculationService(db).calculate_positions(sleeve.id)["closed"]
    return sorted(closed, key=lambda c: (c["closed_at"], c["opened_at"]))


@pytest.fixture
def same_day(db, sleeve):
    """A lot sold at a loss the day after two purchases of one day: its loss is
    disallowed into whichever of them came first, and a later sale closes that one."""
    _trade(db, sleeve, "2026-01-02", "BUY", "10", "50")
    # Stored in this order: the $40 purchase is read first.
    _trade(db, sleeve, "2026-02-02", "BUY", "10", "40", "00000000-0000-0000-0000-00000000000a")
    _trade(db, sleeve, "2026-02-02", "BUY", "10", "30", "00000000-0000-0000-0000-00000000000b")
    _trade(db, sleeve, "2026-02-03", "SELL", "10", "20")   # $300 loss, washed
    _trade(db, sleeve, "2026-03-20", "SELL", "10", "45")   # FIFO: the first Feb 2 lot
    return db.get(Account, sleeve.account_id)


def test_the_order_stored_decides_until_one_is_set(db, sleeve, same_day):
    last = _closed(db, sleeve)[-1]
    # The $40 lot, carrying the $300 disallowed: cost $700.
    assert (last["entry_price"], last["cost"]) == (D(40), D(700))


def test_the_brokerages_order_is_kept_and_read(db, sleeve, same_day):
    trades = same_day_order.trades_on(db, same_day, "XYZ", date(2026, 2, 2), "BUY")
    assert [t.price for t in trades] == [D(40), D(30)]
    same_day_order.set_order(db, same_day, trades, [2, 1])

    # The brokerage took the $30 purchase first: it gets the loss and is sold first.
    last = _closed(db, sleeve)[-1]
    assert (last["entry_price"], last["cost"]) == (D(30), D(600))
    again = same_day_order.trades_on(db, same_day, "XYZ", date(2026, 2, 2), "BUY")
    assert [(t.price, t.day_position) for t in again] == [(D(30), 1), (D(40), 2)]
    assert all(t.day_position_set_at for t in again)

    # Forgotten, it is the order stored again.
    same_day_order.set_order(db, same_day, again, None)
    assert _closed(db, sleeve)[-1]["cost"] == D(700)


def test_an_order_must_name_each_trade_once(db, sleeve, same_day):
    trades = same_day_order.trades_on(db, same_day, "XYZ", date(2026, 2, 2), "BUY")
    for wrong in ([1], [1, 1], [1, 3]):
        with pytest.raises(ValueError):
            same_day_order.set_order(db, same_day, trades, wrong)
    with pytest.raises(ValueError):
        same_day_order.trades_on(db, same_day, "XYZ", date(2026, 2, 2), "SHORT")


def test_the_command_lists_then_stores_only_with_apply(db, sleeve, same_day, monkeypatch, capsys):
    monkeypatch.setattr(cli, "SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)
    args = ("0002", "XYZ", "2026-02-02", "BUY")

    assert cli.set_day_order(*args, None, False, False) == 0
    out = capsys.readouterr().out
    assert "1. 10 @ 40.0000" in out and "2. 10 @ 30.0000" in out

    assert cli.set_day_order(*args, "2,1", False, False) == 0
    assert "Nothing written" in capsys.readouterr().out
    assert _closed(db, sleeve)[-1]["cost"] == D(700)

    assert cli.set_day_order(*args, "2,2", False, True) == 1
    assert cli.set_day_order(*args, "2,1", False, True) == 0
    assert _closed(db, sleeve)[-1]["cost"] == D(600)
    capsys.readouterr()
    assert cli.set_day_order(*args, None, False, False) == 0
    assert "1. 10 @ 30.0000 (set by hand" in capsys.readouterr().out
