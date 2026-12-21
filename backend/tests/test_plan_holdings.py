"""A 401(k) or 529 is read as one day's holdings, at the institution's own prices.

Plaid can send a plan's balance a day newer than its holdings: the new day's
contribution and price move sat in the balance and were read as cash the plan
never held. Every figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

from app.connectors import plaid_reader
from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount
from app.models.perf import DailyValuation
from app.services import plan_cash
from app.services.plaid_link_service import PlaidLinkService
from tests.test_plaid import FakePlaid, owner, plaid_keys  # noqa: F401  (fixtures)

FUNDS = {
    "f-idx": {"security_id": "f-idx", "ticker_symbol": "ZZIDX", "type": "mutual fund", "name": "Example Index Fund",
              "close_price": 21.0, "close_price_as_of": "2026-12-11"},
    "f-mm": {"security_id": "f-mm", "ticker_symbol": "ZZMXX", "type": "mutual fund", "name": "Example Money Market",
             "is_cash_equivalent": True, "close_price": 1.0, "close_price_as_of": "2026-12-11"},
    "f-tr": {"security_id": "f-tr", "ticker_symbol": None, "type": "equity", "name": "Target Retire 2060 Trust"},
}
# Priced on Thursday 10 Dec; the balance (5,300) already holds Friday's 150
# contribution and the index fund's rise to 21.
HELD = [
    {"account_id": "p-plan", "security_id": "f-idx", "quantity": 100, "institution_price": 20.0,
     "institution_value": 2000.0, "institution_price_as_of": "2026-12-10", "cost_basis": 1800.0},
    {"account_id": "p-plan", "security_id": "f-mm", "quantity": 1000, "institution_price": 1.0,
     "institution_value": 1000.0, "institution_price_as_of": "2026-12-10"},
    {"account_id": "p-plan", "security_id": "f-tr", "quantity": 40, "institution_price": 50.0,
     "institution_value": 2000.0, "institution_price_as_of": "2026-12-10"},
]
PLAN = {"account_id": "p-plan", "name": "Example 401(k) Plan", "mask": "7070", "type": "investment",
        "subtype": "401k", "balances": {"current": 5300.0}}


def test_a_plans_day_is_its_holdings_at_their_own_prices_with_no_cash():
    figures = plaid_reader.read_holdings(PLAN, HELD, FUNDS)

    assert figures.day == date(2026, 12, 10)
    assert {p.symbol: p.market_price for p in figures.positions} == {
        "ZZIDX": D("20.0"), "ZZMXX": D("1.0"), "#TARGET RETIRE 2060 TRUST": D("50.0"),
    }
    assert (figures.cash, figures.total) == (D("0"), D("5000.0"))


def test_the_same_holdings_in_a_brokerage_account_are_read_as_before():
    """Outside a plan the balance and holdings are a day old together: each fund moves
    to its close, and what the balance holds beyond the holdings is cash."""
    brokerage = {**PLAN, "subtype": "brokerage"}
    figures = plaid_reader.read_holdings(brokerage, HELD, FUNDS)

    assert figures.day == date(2026, 12, 11)
    assert figures.total == D("5400.00")  # 5,300 and the index fund's 100 move
    assert figures.cash == D("300.00")


def test_a_529_whose_balance_matches_its_holdings_keeps_its_figures_and_takes_their_day():
    portfolio = {"f-p": {"security_id": "f-p", "ticker_symbol": None, "type": "mutual fund",
                         "name": "Example Growth Portfolio"}}
    held = [{"account_id": "p-529", "security_id": "f-p", "quantity": 100, "institution_price": 12.5,
             "institution_value": 1250.0, "institution_price_as_of": "2026-12-10"}]
    account = {"account_id": "p-529", "subtype": "529", "balances": {"current": 1250.0}}
    figures = plaid_reader.read_holdings(account, held, portfolio)

    assert (figures.day, figures.cash, figures.total) == (date(2026, 12, 10), D("0"), D("1250.0"))


def test_cash_a_plan_lists_as_a_holding_is_its_cash():
    funds = {**FUNDS, "c": {"security_id": "c", "ticker_symbol": None, "type": "cash", "name": "Cash"}}
    held = HELD + [{"account_id": "p-plan", "security_id": "c", "quantity": 40, "institution_price": 1.0,
                    "institution_value": 40.0, "institution_price_as_of": "2026-12-10"}]
    figures = plaid_reader.read_holdings(PLAN, held, funds)

    assert (figures.cash, figures.total) == (D("40.0"), D("5040.0"))
    assert "Cash" not in {p.symbol for p in figures.positions}


def test_only_the_plans_seen_are_read_so():
    assert plaid_reader.is_plan("401k") and plaid_reader.is_plan("529")
    assert not any(plaid_reader.is_plan(s) for s in ("brokerage", "roth", "ira", "utma", None))


class Plan(FakePlaid):
    def __init__(self):
        super().__init__(accounts=[PLAN], holdings=HELD)

    def holdings(self, access_token):
        return {"holdings": self.holdings_list, "securities": list(FUNDS.values())}

    def investment_transactions(self, access_token, start, end):
        return {"investment_transactions": [], "securities": list(FUNDS.values())}


def _link(db, owner):
    service = PlaidLinkService(db, Plan())
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ])
    return db.query(Account).filter(Account.client_id == owner.id).one()


def _day(db, account, day):
    return db.query(DailyValuation).filter(
        DailyValuation.account_id == account.id, DailyValuation.as_of_date == day
    ).one()


def test_linking_a_plan_records_the_day_its_holdings_were_priced_with_no_cash(db, owner, plaid_keys):
    account = _link(db, owner)

    day = _day(db, account, date(2026, 12, 10))
    assert (day.basis, day.cash_value, day.total_value) == ("observed", D("0"), D("5000"))
    link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).one()
    assert link.cash_balance == 0


def test_the_repair_clears_cash_a_plans_earlier_days_were_given_(db, owner, plaid_keys):
    account = _link(db, owner)
    link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).one()
    # A day recorded before: the balance's newer money read as cash.
    earlier = _day(db, account, date(2026, 12, 10))
    earlier.cash_value, earlier.total_value = D("300"), D("5300")
    link.cash_balance = D("300")
    db.commit()

    shown = plan_cash.repair(db)
    assert [(a["days"], a["last_cash"]) for a in shown["accounts"]] == [(1, D("300"))]
    assert shown["rebuilt"] == 0
    db.refresh(earlier)
    assert earlier.cash_value == D("300")  # nothing changed without apply

    done = plan_cash.repair(db, apply=True)
    assert done["rebuilt"] == 1
    day = _day(db, account, date(2026, 12, 10))
    assert (day.cash_value, day.total_value, day.securities_value) == (D("0"), D("5000"), D("5000"))
    db.refresh(link)
    assert link.cash_balance == 0
    assert plan_cash.repair(db)["accounts"] == []  # safe to repeat


# ----------------------------------------------------------------------
# The plan's newer balance, shown beside the holdings' day
# ----------------------------------------------------------------------


def test_a_plans_newer_balance_is_kept_beside_its_day_and_never_recorded(db, owner, plaid_keys):
    from app.services.portal_service import PortalService

    account = _link(db, owner)
    link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).one()
    assert link.latest_balance == D("5300")
    # The day stays the holdings' own.
    assert _day(db, account, date(2026, 12, 10)).total_value == D("5000")

    (shown,) = PortalService(db, owner.id).accounts()
    assert shown["not_in_holdings"] == 300.0
    assert shown["value"] == 5300.0  # the account now, as the institution totals it
    assert shown["recorded_value"] == 5000.0 and shown["as_of"] == date(2026, 12, 10)

    (balance,) = PortalService(db, owner.id).positions()["account_balances"]
    assert balance["not_in_holdings"] == 300.0


def test_a_plan_whose_balance_matches_its_holdings_shows_nothing_beside_them(db, owner, plaid_keys):
    from app.services.portal_service import PortalService

    service = PlaidLinkService(db, Plan())
    service.client.accounts_list = [{**PLAN, "balances": {"current": 5000.0}}]
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ])

    (shown,) = PortalService(db, owner.id).accounts()
    assert shown["not_in_holdings"] is None and shown["value"] == 5000.0
    link = db.query(BrokerageAccount).one()
    assert link.latest_balance is None


def test_only_a_plan_keeps_a_newer_balance():
    brokerage = plaid_reader.read_holdings({**PLAN, "subtype": "brokerage"}, HELD, FUNDS)
    assert brokerage.latest is None
    assert plaid_reader.read_holdings(PLAN, HELD, FUNDS).latest == D("5300.0")


def test_a_live_price_does_not_count_the_days_move_twice(db, owner, plaid_keys, monkeypatch):
    """The newer total already holds the day's price move. A holding priced live
    shows that move, so it comes off the line and the account is the newer total."""
    from app.services import live_quotes
    from app.services.portal_service import PortalService

    _link(db, owner)
    live_quotes.forget()
    # The index fund rose from 20 to 21: 100 of the 300 the newer total holds.
    monkeypatch.setattr(live_quotes, "_fetch", lambda symbols: {"ZZIDX": (D("21"), D("20"))})

    (shown,) = PortalService(db, owner.id).accounts()
    assert shown["value"] == 5300.0
    assert shown["not_in_holdings"] == 200.0  # the contribution, not yet in the holdings
    (balance,) = PortalService(db, owner.id).positions(live=True)["account_balances"]
    assert balance["not_in_holdings"] == 200.0
