"""Option contracts read from the institution's holdings, and the cash beside the
settlement fund.

Plaid lists each contract an account holds, at the institution's own price and
value (what its statement shows), with the premium as its cost. Those are now
holdings like any other, so the Holdings view prices every contract and its
unrealised gain adds up. A margin account keeps cash beside its settlement fund
(credits and debits: premiums from written contracts, say), so an account's
cash is its total less every holding, never folded into options. Every ticker
and figure here is invented.
"""
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from app.connectors import plaid_reader
from app.connectors.models import NormalizedPosition
from app.models.perf import DailyHolding, DailyValuation
from app.models.trade import Trade
from app.services import sleeve_routing as routing
from app.services.connection_service import ConnectionService
from app.services.daily_capture_service import DailyCaptureService
from app.services.performance_build_service import PerformanceBuildService, last_market_day
from app.services.plaid_link_service import PlaidLinkService
from app.services.portal_service import PortalService
from tests.test_sleeve_routing import _brokerage

PUT = "AAA270115P00010000"  # written: 2 contracts
CALL = "AAA270115C00015000"  # bought: 1 contract
CLOSED = "AAA261218P00005000"  # written, then bought back by a trade with no contract named

SECURITIES = {
    "s-aaa": {"security_id": "s-aaa", "ticker_symbol": "AAA", "type": "equity",
              "close_price": 12.0, "close_price_as_of": "2026-11-12"},
    "s-mm": {"security_id": "s-mm", "ticker_symbol": "MMFXX", "type": "cash", "name": "Settlement fund"},
    # A written put: Plaid's close for it is days old; the institution's price is the day's.
    "s-put": {"security_id": "s-put", "ticker_symbol": None, "type": "derivative",
              "name": "AAA 01/15/27 10 Put", "close_price": 9.99, "close_price_as_of": "2026-11-06",
              "option_contract": {"contract_type": "put", "expiration_date": "2027-01-15",
                                  "strike_price": 10, "underlying_security_ticker": "AAA"}},
    # A bought call with no close at all.
    "s-call": {"security_id": "s-call", "ticker_symbol": CALL, "type": "derivative",
               "name": "AAA 01/15/27 15 Call", "close_price": None},
    "s-closed": {"security_id": "s-closed", "ticker_symbol": CLOSED, "type": "derivative",
                 "name": "AAA 12/18/26 5 Put"},
}

HOLDINGS = [
    {"account_id": "a", "security_id": "s-aaa", "quantity": 100, "institution_price": 12,
     "institution_value": 1200, "cost_basis": 1000},
    {"account_id": "a", "security_id": "s-mm", "quantity": 300, "institution_price": 1,
     "institution_value": 300},
    {"account_id": "a", "security_id": "s-put", "quantity": -2, "institution_price": 1.5,
     "institution_value": -300, "cost_basis": 400},
    {"account_id": "a", "security_id": "s-call", "quantity": 1, "institution_price": 0.8,
     "institution_value": 80, "cost_basis": 120},
]
# The institution's total: shares 1,200, fund 300, contracts -220, and 1,000 of
# credits kept beside the fund.
ACCOUNT = {"account_id": "a", "name": "Brokerage Account - ****0001 (Margin)", "balances": {"current": 2280}}


def _figures():
    return plaid_reader.read_holdings(ACCOUNT, HOLDINGS, SECURITIES)


def test_contracts_are_holdings_at_the_institutions_own_price_and_premium():
    positions = {p.symbol: p for p in _figures().positions}
    assert set(positions) == {"AAA", PUT, CALL}
    put, call = positions[PUT], positions[CALL]
    # Quantity in contracts, negative when written; price per contract; the
    # institution's price, not Plaid's older close.
    assert (put.quantity, put.market_price, put.security_type) == (D(-2), D("150.0"), "OPTION")
    assert (call.quantity, call.market_price) == (D(1), D("80.0"))
    # The premium per contract held: received for the put, paid for the call.
    assert (put.avg_cost, call.avg_cost) == (D(200), D(120))


def test_cash_is_the_total_less_every_holding_so_credits_beside_the_fund_count():
    figures = _figures()
    # The fund's 300 and the 1,000 of credits beside it; never folded into options.
    assert (figures.cash, figures.total) == (D("1300"), D("2280"))


def test_money_borrowed_on_margin_is_negative_cash():
    held = [h for h in HOLDINGS if h["security_id"] != "s-mm"]
    figures = plaid_reader.read_holdings({**ACCOUNT, "balances": {"current": 480}}, held, SECURITIES)
    # 1,200 of shares and -220 of contracts, worth 480 in all: 500 borrowed.
    assert figures.cash == D("-500")


def test_with_nothing_beside_the_fund_the_fund_is_all_the_cash():
    plain = {"account_id": "a", "name": "Brokerage Account - ****0002", "balances": {"current": 1280}}
    assert plaid_reader.read_holdings(plain, HOLDINGS, SECURITIES).cash == D("300")


def _sell_to_open(row_id, security_id, contracts, premium, day):
    return {"investment_transaction_id": row_id, "account_id": "a", "type": "sell",
            "subtype": "sell short", "date": day, "security_id": security_id,
            "quantity": -contracts, "price": premium, "amount": -contracts * premium * 100,
            "fees": 0, "name": "Sell to open"}


def _recorded(db):
    """A linked account whose history names a contract that was since closed,
    then a day recorded from the holdings above."""
    account, ba = _brokerage(db, name=ACCOUNT["name"])
    ba.default_sleeve_id, ba.sleeve_routes = routing.set_up(db, account)
    db.commit()
    rows = [
        {"investment_transaction_id": "d1", "account_id": "a", "type": "cash", "subtype": "deposit",
         "date": "2026-01-05", "amount": -5000, "quantity": 0, "price": 0, "fees": 0, "name": "Deposit"},
        {"investment_transaction_id": "b1", "account_id": "a", "type": "buy", "subtype": "buy",
         "date": "2026-01-06", "security_id": "s-aaa", "quantity": 100, "price": 10, "amount": 1000,
         "fees": 0, "name": "Buy"},
        _sell_to_open("o1", "s-closed", 1, 0.5, "2026-01-06"),
        # Bought back, but the institution named no contract: set aside, cash kept.
        {"investment_transaction_id": "o2", "account_id": "a", "type": "buy", "subtype": "buy to cover",
         "date": "2026-01-07", "quantity": 1, "price": 0.1, "amount": 10, "fees": 0, "name": "Buy to close"},
    ]
    ConnectionService(db).ingest_batch(ba, plaid_reader.read_investment_transactions(rows, SECURITIES))
    figures = _figures()
    ba.cash_balance = figures.cash  # as the refresh sets it
    DailyCaptureService(db).record(ba, last_market_day(), figures.positions, figures.cash, figures.total)
    return account, ba


def test_the_holdings_view_prices_each_contract_and_its_gain_adds_up(db):
    account, _ = _recorded(db)
    held = PortalService(db, account.client_id).positions()
    rows = {r["symbol"]: r for r in held["positions"]}

    # The closed contract our trades still show open is not held: the
    # institution's list is the whole account.
    assert set(rows) == {"AAA", PUT, CALL}
    put, call = rows[PUT], rows[CALL]
    # Quoted per share; value less premium, received or paid.
    assert (put["price"], put["market_value"], put["cost_basis"]) == (
        pytest.approx(1.5), pytest.approx(-300), pytest.approx(-400)
    )
    assert put["unrealized_gain"] == pytest.approx(100)
    assert put["avg_cost"] == pytest.approx(2.0) and put["is_short"]
    assert (call["market_value"], call["unrealized_gain"]) == (pytest.approx(80), pytest.approx(-40))
    assert {put["strategy_name"], call["strategy_name"]} == {"Options"}

    # Nothing is left to call options; cash is the fund and the credits beside it.
    balance = next(b for b in held["account_balances"] if b["account_id"] == account.id)
    assert balance["options_value"] is None and balance["options_cost"] is None
    assert balance["cash_value"] == pytest.approx(1300)
    assert held["options"] is None

    # Holdings, contracts and cash add up to the institution's total.
    values, _, _ = PortalService(db, account.client_id).live_values()
    assert values[account.id] == pytest.approx(2280)


def test_a_recorded_day_values_the_options_sleeve_from_its_contracts(db):
    account, ba = _recorded(db)
    day = last_market_day()
    contracts = {
        h.symbol: h for h in db.query(DailyHolding).filter(DailyHolding.account_id == account.id)
        if h.symbol in (PUT, CALL)
    }
    assert {h.sleeve_id for h in contracts.values()} == {ba.sleeve_routes["OPTION"]}
    assert (contracts[PUT].market_value, contracts[PUT].avg_cost) == (D("-300.00"), D(200))
    whole = db.query(DailyValuation).filter(
        DailyValuation.account_id == account.id, DailyValuation.as_of_date == day
    ).one()
    # Everything the institution values is listed: nothing left unpriced.
    assert (whole.securities_value, whole.cash_value, whole.unpriced_value) == (
        D("980.00"), D("1300.00"), D("0.00")
    )
    # The Options strategy is its contracts.
    options = db.query(DailyValuation).filter(
        DailyValuation.sleeve_id == ba.sleeve_routes["OPTION"], DailyValuation.as_of_date == day
    ).one()
    assert options.securities_value == D("-220.00")


def _earlier_day(db, account, cash, unpriced):
    """A day recorded a week before the last, with the same total."""
    day = last_market_day() - timedelta(days=7)
    row = db.query(DailyValuation).filter(
        DailyValuation.account_id == account.id, DailyValuation.as_of_date == day
    ).first() or DailyValuation(account_id=account.id, as_of_date=day, flow_in=D(0), flow_out=D(0))
    row.securities_value, row.cash_value, row.total_value = D(2280) - D(cash), D(cash), D(2280)
    row.unpriced_value, row.return_factor, row.basis = D(unpriced), D(1), "observed"
    db.add(row)
    db.commit()


def test_a_margin_accounts_cash_is_checked_like_any_other(db):
    """A day recorded with contracts listed whose cash differs from what the
    transactions work back to means a movement is missing, margin or not."""
    from app.services.account_health import cash_check

    account, _ = _recorded(db)
    assert cash_check(db, account)["state"] == "complete"
    _earlier_day(db, account, cash=300, unpriced=0)
    assert cash_check(db, account)["state"] != "complete"


def test_a_day_recorded_with_its_options_unlisted_is_not_compared_on_cash(db):
    """Before contracts were listed, a day's cash was read as the fund alone and
    the rest folded into options: that cash says nothing about what is missing."""
    from app.services.account_health import cash_check

    account, _ = _recorded(db)
    _earlier_day(db, account, cash=250, unpriced=1000)  # the fund alone that day
    assert cash_check(db, account)["state"] == "complete"


def test_an_account_whose_first_record_lists_contracts_no_trade_holds_starts_there(db):
    """Contracts held before the history on file cannot be valued on any earlier
    day, whether the institution lists them or leaves them in its total."""
    account, ba = _brokerage(db)
    day = date(2026, 11, 12)
    holdings = [
        NormalizedPosition(symbol="AAA", quantity=D(100), market_price=D(12), avg_cost=D(10), security_type="STOCK"),
        NormalizedPosition(symbol=PUT, quantity=D(-2), market_price=D(150), avg_cost=D(200), security_type="OPTION"),
    ]
    ba.default_sleeve_id, ba.sleeve_routes = routing.set_up(db, account)
    db.commit()
    DailyCaptureService(db).record(ba, day, holdings, D(500), D(1400))
    build = PerformanceBuildService(db)
    assert build._options_unexplained_from(account.id, [], [day]) == day

    # A trade on file that holds the contract open explains it.
    opened = Trade(sleeve_id=ba.sleeve_routes["OPTION"], trade_date=day - timedelta(days=30), symbol=PUT,
                   action="SELL", quantity=D(2), price=D(200), commission=D(0), security_type="OPTION")
    assert build._options_unexplained_from(account.id, [opened], [day]) is None


def test_linking_compares_shares_not_contracts():
    """Contracts come and go within days, and a day recorded before they were
    listed has none: the shares are the evidence that two accounts are one."""
    assert PlaidLinkService._same_holdings({"AAA": D(100), PUT: D(-2)}, {"AAA": D(100)}) is True
    assert PlaidLinkService._same_holdings({PUT: D(-2)}, {CALL: D(1)}) is None
