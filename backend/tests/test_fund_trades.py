"""A money-market fund held as an investment is traded like any fund.

In a 401(k) the money-market fund is a holding (Plaid types it a mutual fund
and marks it cash-equivalent). Read as a sweep, its sales vanished while the
purchases they paid for were counted: the fund's shares never went down and the
account seemed to spend cash it never had. Every figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

from app.connectors import plaid_reader
from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount, BrokerageActivity
from app.models.sleeve import Sleeve
from app.models.trade import Trade
from app.services import plaid_reread
from app.services.plaid_link_service import PlaidLinkService
from tests.test_plaid import FakePlaid, owner, plaid_keys  # noqa: F401  (fixtures)

FUNDS = {
    "f-idx": {"security_id": "f-idx", "ticker_symbol": "ZZIDX", "type": "mutual fund", "name": "Example Index Fund"},
    "f-mm": {"security_id": "f-mm", "ticker_symbol": "ZZMXX", "type": "mutual fund", "name": "Example Money Market",
             "is_cash_equivalent": True},
    "f-set": {"security_id": "f-set", "ticker_symbol": "ZZSXX", "type": "cash", "name": "Example Settlement Fund",
              "is_cash_equivalent": True},
}


def _tx(tid, day, sid, kind, quantity, price, name, account="p-plan"):
    # Plaid: a positive amount is money out.
    return {"investment_transaction_id": tid, "account_id": account, "security_id": sid, "type": kind,
            "subtype": kind, "date": day, "quantity": quantity, "price": price,
            "amount": round(quantity * price, 2), "fees": 0, "name": name}


# Wednesday 2 Dec: 1,000 of the money-market fund moved into the index fund.
EXCHANGE = [
    _tx("x-out", "2026-12-02", "f-mm", "sell", -1000, 1.0, "Fund to Fund Out"),
    _tx("x-in", "2026-12-02", "f-idx", "buy", 10, 100.0, "Fund to Fund In"),
]


def test_a_money_market_fund_held_as_an_investment_is_traded_like_any_fund():
    batch = plaid_reader.read_investment_transactions(EXCHANGE, FUNDS)

    assert sorted((t.symbol, t.action.value, t.quantity) for t in batch.trades) == [
        ("ZZIDX", "BUY", D("10")), ("ZZMXX", "SELL", D("1000")),
    ]
    # The sale pays for the purchase: no cash moves on the day.
    assert sum((r.cash_amount for r in batch.raw), D(0)) == 0
    assert batch.skipped == {}


def test_the_accounts_own_cash_fund_still_moves_as_a_sweep():
    rows = [_tx("s1", "2026-12-02", "f-set", "buy", 500, 1.0, "Sweep in")]
    batch = plaid_reader.read_investment_transactions(rows, FUNDS)

    assert batch.trades == [] and batch.skipped == {"sweep": 1}


PLAN = {"account_id": "p-plan", "name": "Example 401(k) Plan", "mask": "7070", "type": "investment",
        "subtype": "401k", "balances": {"current": 1600.0}}
HELD = [
    {"account_id": "p-plan", "security_id": "f-idx", "quantity": 10, "institution_price": 100.0,
     "institution_value": 1000.0, "institution_price_as_of": "2026-12-10"},
    {"account_id": "p-plan", "security_id": "f-mm", "quantity": 600, "institution_price": 1.0,
     "institution_value": 600.0, "institution_price_as_of": "2026-12-10"},
]


class Plan(FakePlaid):
    def __init__(self):
        super().__init__(accounts=[PLAN], holdings=HELD)
        self.asked = 0

    def holdings(self, access_token):
        return {"holdings": self.holdings_list, "securities": list(FUNDS.values())}

    def investment_transactions(self, access_token, start, end):
        self.asked += 1
        return {"investment_transactions": [dict(r) for r in EXCHANGE], "securities": list(FUNDS.values())}


def _link(db, owner, plaid):
    service = PlaidLinkService(db, plaid)
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ])
    return db.query(Account).filter(Account.client_id == owner.id).one()


def _trades(db, account):
    return {t.external_id: t for t in db.query(Trade).join(Sleeve).filter(Sleeve.account_id == account.id)}


def test_rows_stored_as_sweeps_are_read_again_and_the_sale_is_put_back(db, owner, plaid_keys):
    plaid = Plan()
    account = _link(db, owner, plaid)
    link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).one()
    # As the old reader left it: the sale set aside, its trade never made.
    sale = db.query(BrokerageActivity).filter(BrokerageActivity.source_activity_id == "plaid:x-out").one()
    sale.outcome, sale.cash_amount = plaid_reader.SWEEP, D(0)
    db.delete(_trades(db, account)["plaid:x-out"])
    db.commit()

    shown = plaid_reread.reread(db, PlaidLinkService(db, plaid), "7070")
    [item] = shown["accounts"]
    assert item["changed"] == [{"from": "skipped:sweep", "to": "trade", "symbol": "ZZMXX", "rows": 1}]
    assert item["new"] == 0
    assert "plaid:x-out" not in _trades(db, account)  # nothing changed without apply

    plaid_reread.reread(db, PlaidLinkService(db, plaid), "7070", apply=True)
    trades = _trades(db, account)
    assert trades["plaid:x-out"].quantity == D("1000") and len(trades) >= 2
    db.refresh(sale)
    assert (sale.outcome, sale.cash_amount) == ("trade", D("1000.00"))

    # Repeating finds nothing to change, and adds no second trade.
    again = plaid_reread.reread(db, PlaidLinkService(db, plaid), "7070", apply=True)
    assert again["accounts"][0]["changed"] == [] and len(_trades(db, account)) == len(trades)
    assert link.status == "mapped"


def test_an_account_that_matches_nothing_is_not_asked_for(db, owner, plaid_keys):
    plaid = Plan()
    _link(db, owner, plaid)
    asked = plaid.asked

    assert plaid_reread.reread(db, PlaidLinkService(db, plaid), "0000")["accounts"] == []
    assert plaid.asked == asked


class PlanWithMore(Plan):
    """Plaid now also sends a contribution from weeks a custodian's file holds."""

    def __init__(self):
        super().__init__()
        self.more = []

    def investment_transactions(self, access_token, start, end):
        answer = super().investment_transactions(access_token, start, end)
        answer["investment_transactions"] += [dict(r) for r in self.more]
        return answer


def test_a_row_not_on_file_is_listed_and_left_alone_unless_asked(db, owner, plaid_keys):
    plaid = PlanWithMore()
    account = _link(db, owner, plaid)
    sale = db.query(BrokerageActivity).filter(BrokerageActivity.source_activity_id == "plaid:x-out").one()
    sale.outcome, sale.cash_amount = plaid_reader.SWEEP, D(0)
    db.delete(_trades(db, account)["plaid:x-out"])
    db.commit()
    plaid.more = [_tx("c-old", "2026-09-11", "f-idx", "buy", 3, 100.0, "Plan Contribution")]

    shown = plaid_reread.reread(db, PlaidLinkService(db, plaid), "7070", apply=True)
    [item] = shown["accounts"]
    assert [(r["date"], r["symbol"]) for r in item["new_rows"]] == [(date(2026, 9, 10), "ZZIDX")]  # traded the weekday before it settled
    trades = _trades(db, account)
    assert "plaid:x-out" in trades  # the row on file is read again
    assert "plaid:c-old" not in trades  # the new one is not added
    assert not db.query(BrokerageActivity).filter(BrokerageActivity.source_activity_id == "plaid:c-old").count()

    plaid_reread.reread(db, PlaidLinkService(db, plaid), "7070", apply=True, add_new=True)
    assert "plaid:c-old" in _trades(db, account)
