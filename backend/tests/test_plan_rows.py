"""A plan's contributions and reinvested dividends: the money and the purchase.

Plaid sends each as one purchase row. A plan holds no cash, so read as a purchase
alone it looked like cash spent that never came in, and a contribution looked like
a gain. Each is now that purchase and a money row, as the custodian's own file has
them. Every figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

from app.connectors import plaid_reader
from app.models.brokerage_connection import BrokerageActivity
from app.models.cash_activity import CashActivity
from app.models.trade import Trade
from tests.test_account_imports import _base, _files, _two_source_report
from tests.test_plaid import owner, plaid_keys  # noqa: F401 - fixtures
from tests.test_vanguard_report import account  # noqa: F401 - fixture

FUNDS = {
    "f-idx": {"security_id": "f-idx", "ticker_symbol": "ZZIDX", "type": "mutual fund", "name": "Example Index Fund"},
    "f-mm": {"security_id": "f-mm", "ticker_symbol": "ZZMXX", "type": "mutual fund", "name": "Example Money Market",
             "is_cash_equivalent": True},
    "f-qqq": {"security_id": "f-qqq", "ticker_symbol": "QQQ", "type": "mutual fund", "name": "QQQ FUND"},
}


def _tx(tid, day, sid, kind, subtype, quantity, price, name):
    # Plaid: a positive amount is money out.
    return {"investment_transaction_id": tid, "account_id": "p-plan", "security_id": sid, "type": kind,
            "subtype": subtype, "date": day, "quantity": quantity, "price": price,
            "amount": round(quantity * price, 2), "fees": 0, "name": name}


ROWS = [
    _tx("c1", "2026-12-03", "f-idx", "buy", "contribution", 3, 100.0, "Plan Contribution"),
    _tx("d1", "2026-12-01", "f-mm", "buy", "dividend reinvestment", 40, 1.0, "Daily Accrual Dividends"),
    _tx("x-out", "2026-12-15", "f-mm", "sell", "sell", -500, 1.0, "Fund to Fund Out"),
    _tx("x-in", "2026-12-15", "f-idx", "buy", "buy", 5, 100.0, "Fund to Fund In"),
]


def test_a_plans_contribution_is_money_in_and_the_purchase_with_no_cash_moved():
    batch = plaid_reader.read_investment_transactions(ROWS, FUNDS, plan=True)

    money = {c.external_id: c for c in batch.cash}
    assert (money["plaid:c1:in"].type, money["plaid:c1:in"].amount) == ("CONTRIBUTION", D("300"))
    assert (money["plaid:d1:income"].type, money["plaid:d1:income"].amount) == ("DIVIDEND", D("40"))
    assert money["plaid:d1:income"].symbol == "ZZMXX"  # income from the fund that paid it
    raw = {r.source_id: r for r in batch.raw}
    assert raw["plaid:c1:in"].is_external_flow and not raw["plaid:d1:income"].is_external_flow
    # Every row together moves no cash: a plan holds none.
    assert sum((r.cash_amount for r in batch.raw), D(0)) == 0
    # The purchases are still purchases, and the exchange is as it was.
    assert sorted(t.external_id for t in batch.trades) == ["plaid:c1", "plaid:d1", "plaid:x-in", "plaid:x-out"]
    assert "plaid:x-in:in" not in money and "plaid:x-in:income" not in money


def test_a_brokerage_account_reads_the_same_rows_as_before():
    """A brokerage account's dividend comes as its own row beside the reinvestment;
    it gets no money row added."""
    batch = plaid_reader.read_investment_transactions(ROWS, FUNDS)

    assert batch.cash == []
    assert len(batch.raw) == len(ROWS)


def test_a_contribution_the_file_already_holds_keeps_no_money_of_its_own(client, db, account):  # noqa: F811
    """The file has the contribution as two rows (pre-tax and match) and its "Funds
    received"; the feed's purchase is that, and so is its money row."""
    assert client.post(_base(account, db), files=_files(_two_source_report(), "report.xlsx")).status_code == 200
    trades = db.query(Trade).count()
    money = db.query(CashActivity).count()
    from app.services.connection_service import REPORT_TWIN, ConnectionService

    feed = [_tx("t9", "2026-10-23", "f-qqq", "buy", "contribution", 2.688, 132.30, "Plan Contribution")]
    batch = plaid_reader.read_investment_transactions(feed, FUNDS, plan=True)
    ConnectionService(db, connector=object()).ingest_batch(account, batch)

    assert db.query(Trade).count() == trades
    assert db.query(CashActivity).count() == money
    rows = {
        r.source_activity_id: r
        for r in db.query(BrokerageActivity).filter(BrokerageActivity.source_activity_id.like("plaid:t9%"))
    }
    assert {k: (r.outcome, r.cash_amount) for k, r in rows.items()} == {
        "plaid:t9": (REPORT_TWIN, D("0")), "plaid:t9:in": (REPORT_TWIN, D("0")),
    }


def test_a_contribution_not_on_file_counts_as_money_in(db, account):  # noqa: F811
    from app.services.cash_ledger import CashLedger
    from app.services.connection_service import ConnectionService

    from datetime import datetime, timezone

    account.cash_balance, account.cash_balance_at = D(0), datetime(2026, 12, 4, tzinfo=timezone.utc)
    db.commit()
    batch = plaid_reader.read_investment_transactions(ROWS[:1], FUNDS, plan=True)
    ConnectionService(db, connector=object()).ingest_batch(account, batch)

    ledger = CashLedger.for_accounts(db, [account.account_id])
    day = date(2026, 12, 2)  # the trade day, worked back from settlement
    assert ledger.changes[day] == 0  # nothing spent from cash
    assert ledger.external[day] == D("300")  # and the money came from outside


def test_a_contribution_stored_before_gets_its_money_row_when_read_again(db, owner, plaid_keys):  # noqa: F811
    from app.models.account import Account
    from app.services import plaid_reread
    from app.services.plaid_link_service import PlaidLinkService
    from tests.test_fund_trades import Plan, _link

    class WithContribution(Plan):
        def investment_transactions(self, access_token, start, end):
            answer = super().investment_transactions(access_token, start, end)
            answer["investment_transactions"] += [
                _tx("c1", "2026-12-03", "f-idx", "buy", "contribution", 3, 100.0, "Plan Contribution"),
            ]
            return answer

    plaid = WithContribution()
    account = _link(db, owner, plaid)
    # As the reader before this left it: the purchase alone, its money row never made.
    db.query(BrokerageActivity).filter(BrokerageActivity.source_activity_id == "plaid:c1:in").delete()
    db.query(CashActivity).filter(CashActivity.external_id == "plaid:c1:in").delete()
    db.commit()

    shown = plaid_reread.reread(db, PlaidLinkService(db, plaid), "7070")
    [item] = shown["accounts"]
    assert {"from": "none", "to": "cash (its money)", "symbol": "ZZIDX", "rows": 1} in item["changed"]
    assert item["new"] == 0

    plaid_reread.reread(db, PlaidLinkService(db, plaid), "7070", apply=True)
    added = db.query(CashActivity).filter(CashActivity.external_id == "plaid:c1:in").one()
    assert (added.type, added.amount) == ("CONTRIBUTION", D("300"))
    assert db.get(Account, account.id) is not None
    again = plaid_reread.reread(db, PlaidLinkService(db, plaid), "7070", apply=True)
    assert again["accounts"][0]["changed"] == []
    assert db.query(CashActivity).filter(CashActivity.external_id == "plaid:c1:in").count() == 1
