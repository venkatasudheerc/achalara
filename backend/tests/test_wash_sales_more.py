"""Wash sales beyond shares bought back, and returns of capital.

Offline, with invented tickers and round figures. Each rule moves only the
brokerage's reading of a lot (``cost``, ``proceeds``, ``disallowed_loss``,
``reported_gain``); ``realized_gain``, what happened, never moves.

- Closing a short sale of stock at a loss, with another short of it opened
  within 30 days either side: the law's wash sale (``wash_rule`` "law").
- A written option bought back at a loss, with the same contract written
  again within 30 days either side: the custodian's (``"custodian"``).
- A written put bought back at a loss, with shares of its underlying received
  by another put's assignment within 30 days either side: the custodian's.
- A return of capital lowers the cost of the shares held; past nothing, the
  rest is a gain.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.models.account import Account
from app.models.basis_adjustment import FROM_1099, BasisAdjustment
from app.models.client import Client
from app.models.sleeve import Sleeve
from app.models.strategy import Strategy
from app.models.trade import Trade
from app.services.corporate_actions import adjusted_trades
from app.services.portfolio_calculation import PortfolioCalculationService
from app.services.tax_lots import CUSTODIAN, LAW, match_lots

D = Decimal
PUT = "XYZ270115P00050000"  # a written put on XYZ
OTHER_PUT = "XYZ260320P00050000"  # another put on XYZ, assigned
OTHER_STRIKE = "XYZ270115P00045000"


def _t(day, action, qty, price, symbol="XYZ", **marks):
    _t.count += 1
    return SimpleNamespace(
        id=f"w{_t.count}",
        trade_date=date.fromisoformat(day),
        symbol=symbol,
        action=action,
        quantity=D(str(qty)),
        price=D(str(price)),
        commission=D(0),
        **marks,
    )


_t.count = 0


def _match(trades, **options):
    options.setdefault("as_of", date(2030, 1, 1))
    return match_lots(trades, **options)


# -- 1. a short sale closed at a loss, and another short (the law) ---------


def test_a_short_closed_at_a_loss_and_shorted_again_carries_the_loss():
    trades = [
        _t("2026-03-02", "SELL", 65, 100),  # short 65
        _t("2026-03-09", "BUY", 65, 101),  # covered: a loss of 65
        _t("2026-03-27", "SELL", 33, 98),  # a new short of 33, 18 days later
        _t("2026-05-01", "BUY", 33, 95),
    ]
    loss, later = _match(trades)["closed"]

    # Only the part the new short replaces is disallowed: 65 x 33/65.
    assert (loss["cost"], loss["proceeds"]) == (D(6565), D(6500))
    assert (loss["disallowed_loss"], loss["reported_gain"]) == (D(33), D(-32))
    assert loss["adjustments"] == ["wash"] and loss["wash_rule"] == LAW
    # The new short's proceeds are 33 less, so the loss comes back on closing.
    assert (later["cost"], later["proceeds"]) == (D(3135), D(3201))
    assert later["reported_gain"] == D(66) and later["wash_rule"] == LAW
    # What happened is unchanged.
    assert (loss["realized_gain"], later["realized_gain"]) == (D(-65), D(99))
    assert later["realized_gain"] - later["reported_gain"] == D(33)


@pytest.mark.parametrize("reshorted, washed", [("2026-04-08", True), ("2026-04-09", False)])
def test_a_short_opened_after_the_cover_counts_up_to_30_days(reshorted, washed):
    trades = [
        _t("2026-03-02", "SELL", 10, 100),
        _t("2026-03-09", "BUY", 10, 105),
        _t(reshorted, "SELL", 10, 100),
    ]
    (loss,) = _match(trades)["closed"]
    assert loss["disallowed_loss"] == (D(50) if washed else D(0))
    assert loss["realized_gain"] == D(-50)


@pytest.mark.parametrize("opened, washed", [("2026-01-31", True), ("2026-01-30", False)])
def test_a_short_still_open_from_up_to_30_days_before_counts(opened, washed):
    trades = [
        _t("2026-01-02", "SELL", 10, 100),
        _t(opened, "SELL", 10, 100),
        _t("2026-03-02", "BUY", 10, 105),  # covers the first short (FIFO)
    ]
    result = _match(trades)
    (loss,) = result["closed"]
    assert loss["disallowed_loss"] == (D(50) if washed else D(0))
    (still_short,) = result["open"]
    assert still_short["cost_basis"] == D(-1000)  # what happened
    assert still_short["tax_cost"] == (D(-950) if washed else D(-1000))


def test_a_long_purchase_does_not_replace_a_short_and_long_rules_stay_the_law():
    trades = [
        _t("2026-03-02", "SELL", 10, 100),
        _t("2026-03-09", "BUY", 20, 105),  # covers 10, and buys 10
    ]
    (loss,) = _match(trades)["closed"]
    assert loss["disallowed_loss"] == D(0) and loss["wash_rule"] is None

    long_wash = _match(
        [
            _t("2026-01-05", "BUY", 10, 100),
            _t("2026-01-12", "SELL", 10, 90),
            _t("2026-01-20", "BUY", 10, 92),
        ]
    )["closed"][0]
    assert long_wash["disallowed_loss"] == D(100) and long_wash["wash_rule"] == LAW


# -- 2. a written option bought back at a loss, written again (custodian) --


def test_a_written_option_bought_back_at_a_loss_and_written_again():
    trades = [
        _t("2026-02-02", "SELL", 1, 200, PUT),
        _t("2026-02-16", "BUY", 1, 300, PUT),  # a loss of 100
        _t("2026-03-10", "SELL", 1, 250, PUT),  # the same contract, 22 days later
        _t("2026-04-01", "BUY", 1, 100, PUT),
    ]
    loss, later = _match(trades)["closed"]

    assert loss["disallowed_loss"] == D(100) and loss["reported_gain"] == D(0)
    assert loss["adjustments"] == ["written_option", "wash"]
    assert loss["wash_rule"] == CUSTODIAN
    assert (later["cost"], later["proceeds"], later["reported_gain"]) == (
        D(100),
        D(150),
        D(50),
    )
    assert later["wash_rule"] == CUSTODIAN
    assert (loss["realized_gain"], later["realized_gain"]) == (D(-100), D(150))


def test_another_contract_on_the_same_shares_is_not_the_same_option():
    trades = [
        _t("2026-02-02", "SELL", 1, 200, PUT),
        _t("2026-02-16", "BUY", 1, 300, PUT),
        _t("2026-02-20", "SELL", 1, 250, OTHER_STRIKE),
    ]
    (loss,) = _match(trades)["closed"]
    assert loss["disallowed_loss"] == D(0) and loss["wash_rule"] is None


@pytest.mark.parametrize("written, washed", [("2026-03-18", True), ("2026-03-19", False)])
def test_a_contract_written_again_counts_up_to_30_days_after(written, washed):
    trades = [
        _t("2026-02-02", "SELL", 1, 200, PUT),
        _t("2026-02-16", "BUY", 1, 300, PUT),
        _t(written, "SELL", 1, 250, PUT),
    ]
    assert _match(trades)["closed"][0]["disallowed_loss"] == (D(100) if washed else D(0))


@pytest.mark.parametrize("written, washed", [("2026-01-17", True), ("2026-01-16", False)])
def test_a_contract_written_up_to_30_days_before_and_still_open_counts(written, washed):
    trades = [
        _t("2026-01-02", "SELL", 1, 200, PUT),
        _t(written, "SELL", 1, 250, PUT),
        _t("2026-02-16", "BUY", 1, 300, PUT),  # closes the first (FIFO)
    ]
    (loss,) = _match(trades)["closed"]
    assert loss["disallowed_loss"] == (D(100) if washed else D(0))
    assert loss["realized_gain"] == D(-100)


# -- 3. a written put's loss, and shares another put delivered (custodian) --


def _put_loss_then_assignment(assigned_on, sell_shares=True):
    """A put bought back at a loss of 100; another put (premium 150) assigned,
    delivering 100 shares at the strike, 50, read at 48.50 after its premium."""
    trades = [
        _t("2026-01-02", "SELL", 1, 150, OTHER_PUT),
        _t("2026-02-02", "SELL", 1, 200, PUT),
        _t("2026-02-16", "BUY", 1, 300, PUT),
        _t(assigned_on, "BUY", 100, "48.5", delivered_by=OTHER_PUT),
        _t(assigned_on, "BUY", 1, 150, OTHER_PUT, option_assigned=True),
    ]
    if sell_shares:
        trades.append(_t("2026-06-01", "SELL", 100, 55))
    return trades


def test_a_puts_loss_goes_into_the_shares_another_puts_assignment_delivered():
    result = _match(_put_loss_then_assignment("2026-03-06"))
    by_symbol = {(row["symbol"], str(row["closed_at"])): row for row in result["closed"]}
    put = by_symbol[(PUT, "2026-02-16")]
    assigned = by_symbol[(OTHER_PUT, "2026-03-06")]
    shares = by_symbol[("XYZ", "2026-06-01")]

    assert put["disallowed_loss"] == D(100) and put["reported_gain"] == D(0)
    assert put["wash_rule"] == CUSTODIAN
    # The assigned put has no gain of its own, in either reading.
    assert assigned["realized_gain"] == D(0) and assigned["reported_gain"] == D(0)
    # Shares: strike 5,000, less the assigned put's premium 150 (what
    # happened), plus the other put's 100 disallowed (the custodian's reading).
    assert shares["realized_gain"] == D(650)
    assert (shares["cost"], shares["proceeds"]) == (D(4950), D(5500))
    assert shares["reported_gain"] == D(550) and shares["wash_rule"] == CUSTODIAN


@pytest.mark.parametrize("assigned_on, washed", [("2026-03-18", True), ("2026-03-19", False)])
def test_shares_delivered_up_to_30_days_after_the_puts_loss_count(assigned_on, washed):
    result = _match(_put_loss_then_assignment(assigned_on, sell_shares=False))
    (shares,) = [p for p in result["open"] if p["symbol"] == "XYZ"]
    assert shares["cost_basis"] == D(4850)
    assert shares["tax_cost"] == (D(4950) if washed else D(4850))


@pytest.mark.parametrize("assigned_on, washed", [("2026-01-17", True), ("2026-01-16", False)])
def test_shares_delivered_up_to_30_days_before_the_puts_loss_count(assigned_on, washed):
    trades = [
        _t("2026-01-02", "SELL", 1, 150, OTHER_PUT),
        _t("2026-01-05", "SELL", 1, 200, PUT),
        _t(assigned_on, "BUY", 100, "48.5", delivered_by=OTHER_PUT),
        _t(assigned_on, "BUY", 1, 150, OTHER_PUT, option_assigned=True),
        _t("2026-02-16", "BUY", 1, 300, PUT),
    ]
    result = _match(trades)
    put = next(r for r in result["closed"] if r["symbol"] == PUT)
    assert put["disallowed_loss"] == (D(100) if washed else D(0))
    (shares,) = [p for p in result["open"] if p["symbol"] == "XYZ"]
    assert shares["tax_cost"] == (D(4950) if washed else D(4850))


def test_shares_bought_in_the_market_do_not_take_a_puts_loss():
    trades = [
        _t("2026-02-02", "SELL", 1, 200, PUT),
        _t("2026-02-16", "BUY", 1, 300, PUT),
        _t("2026-02-20", "BUY", 100, 50),
    ]
    result = _match(trades)
    assert result["closed"][0]["disallowed_loss"] == D(0)
    assert result["open"][0]["tax_cost"] == D(5000)


# -- through the account: the put and the shares in different sleeves -----


@pytest.fixture
def account(db):
    owner = Client(name="Wash Owner", email="wash@example.com")
    db.add(owner)
    db.flush()
    account = Account(client_id=owner.id, name="Wash")
    db.add(account)
    db.commit()
    return account


def _sleeve(db, account, name) -> Sleeve:
    strategy = Strategy(name=name)
    db.add(strategy)
    db.flush()
    sleeve = Sleeve(
        account_id=account.id, strategy_id=strategy.id, accounting_method="FIFO"
    )
    db.add(sleeve)
    db.commit()
    return sleeve


def _stored(db, sleeve, day, action, qty, price, symbol="XYZ", notes=None) -> Trade:
    trade = Trade(
        sleeve_id=sleeve.id,
        trade_date=date.fromisoformat(day),
        symbol=symbol,
        action=action,
        quantity=D(str(qty)),
        price=D(str(price)),
        commission=D(0),
        notes=notes,
    )
    db.add(trade)
    db.commit()
    return trade


def test_the_puts_loss_reaches_shares_held_in_another_sleeve(db, account):
    options, stocks = _sleeve(db, account, "Options"), _sleeve(db, account, "Stocks")
    _stored(db, options, "2026-01-02", "SELL", 1, 150, OTHER_PUT)
    _stored(db, options, "2026-02-02", "SELL", 1, 200, PUT)
    _stored(db, options, "2026-02-16", "BUY", 1, 300, PUT)
    _stored(db, options, "2026-03-06", "BUY", 1, 0, OTHER_PUT, "Assignment: PUT XYZ $50")
    _stored(db, stocks, "2026-03-06", "BUY", 100, 50)

    calc = PortfolioCalculationService(db)
    option_side, share_side = (
        calc.calculate_positions(options.id),
        calc.calculate_positions(stocks.id),
    )

    # Each sleeve lists only its own symbols.
    assert {r["symbol"] for r in option_side["closed"]} == {PUT, OTHER_PUT}
    assert option_side["open"] == [] and share_side["closed"] == []
    put = next(r for r in option_side["closed"] if r["symbol"] == PUT)
    assert put["disallowed_loss"] == D(100) and put["wash_rule"] == CUSTODIAN
    assert put["realized_gain"] == D(-100)
    (shares,) = share_side["open"]
    assert shares["cost_basis"] == D(4850)  # the assigned put's premium, as before
    assert shares["tax_cost"] == D(4950)  # and the other put's loss on top


# -- 4. many contracts assigned together: the premium is spread evenly -----


def test_an_assignment_of_contracts_written_at_two_premiums_spreads_it_evenly(db, account):
    options, stocks = _sleeve(db, account, "Options"), _sleeve(db, account, "Stocks")
    contract = "XYZ261218P00050000"
    _stored(db, options, "2026-09-01", "SELL", 120, 300, contract)
    _stored(db, options, "2026-10-01", "SELL", 80, 200, contract)
    _stored(db, options, "2026-12-18", "BUY", 200, 0, contract, "Assignment: PUT XYZ $50")
    first = _stored(db, stocks, "2026-12-18", "BUY", 10000, 50)
    second = _stored(db, stocks, "2026-12-18", "BUY", 10000, 50)

    views = {v.id: v for v in adjusted_trades(db, db.query(Trade).all())}
    # 52,000 of premium over 20,000 shares: 2.60 off every share.
    assert views[first.id].price == views[second.id].price == D("47.4")

    calc = PortfolioCalculationService(db)
    (shares,) = calc.calculate_positions(stocks.id)["open"]
    assert shares["cost_basis"] == shares["tax_cost"] == D(50 * 20000 - 52000)
    lots = calc.calculate_positions(options.id)["closed"]
    # The contracts close at the average premium: what happened still shows
    # +4,800 and -4,800; the brokerage's reading shows no gain on either.
    assert sorted(lot["realized_gain"] for lot in lots) == [D(-4800), D(4800)]
    assert [lot["reported_gain"] for lot in lots] == [D(0), D(0)]


# -- 5. return of capital --------------------------------------------------


def test_a_return_of_capital_lowers_the_cost_of_the_shares_held():
    trades = [
        _t("2026-01-05", "BUY", 100, 10),
        _t("2026-03-31", "BUY", 50, 10),  # held at the end of the day: counts
        _t("2026-04-01", "BUY", 50, 10),  # bought the day after: does not
        _t("2026-06-01", "SELL", 200, 12),
    ]
    result = _match(trades, basis_adjustments={"XYZ": [(date(2026, 3, 31), D(2))]})

    cost = sum(row["cost"] for row in result["closed"])
    assert cost == D(150 * 8 + 50 * 10)
    assert sum(row["realized_gain"] for row in result["closed"]) == D(400)
    assert sum(row["reported_gain"] for row in result["closed"]) == D(700)
    assert result["marked"] == []


def test_a_return_of_capital_beyond_the_cost_is_a_gain():
    trades = [_t("2026-01-05", "BUY", 100, 10), _t("2027-03-01", "SELL", 100, 12)]
    result = _match(
        trades, basis_adjustments={"XYZ": [(date(2027, 2, 1), D(12))]}
    )

    (beyond,) = result["marked"]
    assert beyond["adjustments"] == ["return_of_capital"]
    assert (beyond["cost"], beyond["proceeds"], beyond["reported_gain"]) == (
        D(0),
        D(200),
        D(200),
    )
    assert beyond["term"] == "long" and beyond["realized_gain"] == D(0)
    (sale,) = result["closed"]
    assert (sale["cost"], sale["reported_gain"]) == (D(0), D(1200))
    assert sale["realized_gain"] == D(200)


def test_a_return_of_capital_on_file_is_read_for_the_account(db, account):
    stocks = _sleeve(db, account, "Stocks")
    _stored(db, stocks, "2026-01-05", "BUY", 100, 10)
    db.add(
        BasisAdjustment(
            account_id=account.id,
            symbol="XYZ",
            effective_date=date(2026, 3, 31),
            kind="return_of_capital",
            amount_per_share=D("1.5"),
            source=FROM_1099,
        )
    )
    db.commit()

    (held,) = PortfolioCalculationService(db).calculate_positions(stocks.id)["open"]
    assert held["cost_basis"] == D(1000)  # what was paid
    assert held["tax_cost"] == D(850)
    assert held["returned_capital"] == D(150)


def test_closed_positions_say_whose_reading_a_wash_sale_is(db, account, client):
    options = _sleeve(db, account, "Options")
    _stored(db, options, "2026-02-02", "SELL", 1, 200, PUT)
    _stored(db, options, "2026-02-16", "BUY", 1, 300, PUT)
    _stored(db, options, "2026-03-10", "SELL", 1, 250, PUT)

    body = client.get(
        f"/api/v1/clients/{account.client_id}/accounts/{account.id}"
        f"/sleeves/{options.id}/positions/closed"
    ).json()
    (row,) = body["positions"]
    assert row["disallowed_loss"] == 100 and row["wash_rule"] == "custodian"
