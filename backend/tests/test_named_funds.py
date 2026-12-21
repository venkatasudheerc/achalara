"""A holding with no ticker is a fund, and sits with the account's funds.

Plaid types a plan's target-date trust ``equity``; read as a stock, it was routed
to Stocks with its earlier rows from the custodian's file. Every figure here is
invented.
"""
from datetime import date
from decimal import Decimal as D

from app.connectors import plaid_reader
from app.models.brokerage_connection import BrokerageAccount
from app.models.perf import CorporateAction, DailyHolding
from app.models.trade import Trade
from app.services import fund_placement
from app.services.portal_service import PortalService, type_group
from app.services.sleeve_routing import sleeve_for_type
from tests.test_plan_holdings import _link
from tests.test_plaid import owner, plaid_keys  # noqa: F401  (fixtures)

TRUST = {"security_id": "t", "ticker_symbol": None, "type": "equity", "name": "Example Retire 2060 Trust"}


def test_a_holding_with_no_ticker_is_a_fund_whatever_plaid_types_it():
    assert plaid_reader.security_type_of(TRUST) == "MUTUAL_FUND"
    assert plaid_reader.security_type_of({"ticker_symbol": "AAA", "type": "equity"}) == "STOCK"
    assert plaid_reader.security_type_of({"ticker_symbol": "ZZIDX", "type": "mutual fund"}) == "MUTUAL_FUND"
    rows = [{"investment_transaction_id": "c1", "account_id": "a", "security_id": "t", "type": "buy",
             "subtype": "buy", "date": "2026-12-03", "quantity": 2, "price": 50.0, "amount": 100.0, "fees": 0,
             "name": "Fund to Fund In"}]
    (trade,) = plaid_reader.read_investment_transactions(rows, {"t": TRUST}).trades
    assert trade.security_type == "MUTUAL_FUND"


def test_funds_are_said_to_be_funds_not_other():
    assert type_group("MUTUAL_FUND", "ZZIDX") == "fund"
    assert type_group("STOCK", "#EXAMPLE RETIRE 2060 TRUST") == "fund"  # typed a stock before
    assert type_group("STOCK", "AAA") == "stock"
    assert type_group(None, "ZZZ") == "other"


def test_the_repair_moves_a_trust_and_its_earlier_name_into_mutual_funds(db, owner, plaid_keys):  # noqa: F811
    account = _link(db, owner)
    link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).one()
    stocks, funds = sleeve_for_type(link, "STOCK"), sleeve_for_type(link, "MUTUAL_FUND")
    # As before this: the trust and the file's name for it, both in Stocks.
    name = "#EXAMPLE RETIRE 2060 TRUST"
    for symbol, day in (("ZZOLD1", date(2026, 9, 1)), (name, date(2026, 12, 1))):
        db.add(Trade(sleeve_id=stocks, trade_date=day, symbol=symbol, action="BUY", quantity=D(2),
                     price=D(50), commission=D(0), security_type="STOCK", external_id=f"x:{symbol}"))
    db.add(CorporateAction(symbol="ZZOLD1", effective_date=date(2026, 11, 1), action_type="RENAME",
                           ratio=D(1), new_symbol=name, source="manual"))
    db.add(DailyHolding(account_id=account.id, sleeve_id=stocks, as_of_date=date(2026, 12, 10), symbol=name,
                        quantity=D(4), price=D(50), market_value=D(200)))
    db.commit()

    shown = fund_placement.repair(db)
    assert [(m["symbols"], m["from"], m["to"]) for m in shown["moves"]] == [
        ([name, "ZZOLD1"], "Stocks", "Mutual funds")
    ]
    assert db.query(Trade).filter(Trade.symbol == name).one().sleeve_id == stocks  # nothing moved yet

    fund_placement.repair(db, apply=True)
    assert {t.sleeve_id for t in db.query(Trade).filter(Trade.symbol.in_([name, "ZZOLD1"]))} == {funds}
    held = db.query(DailyHolding).filter(DailyHolding.symbol == name, DailyHolding.as_of_date == date(2026, 12, 10))
    assert held.one().sleeve_id == funds
    assert fund_placement.repair(db)["moves"] == []  # safe to repeat

    rows = PortalService(db, owner.id).positions()["positions"]
    assert {r["symbol"]: r["security_type"] for r in rows}[name] == "fund"
