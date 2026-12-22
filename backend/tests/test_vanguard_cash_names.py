"""Vanguard's own name for a cash row says what it is.

Vanguard sends margin interest and tax withheld to Plaid as a "miscellaneous
fee", and a fee credit as "interest". Its activity report names the same rows
"Interest charge", "Withholding" and "Fee", and that is how the file reads them;
the feed now reads them the same way. Every figure here is invented.
"""
from decimal import Decimal as D

from app.connectors import plaid_reader
from app.models.account import Account
from app.models.cash_activity import MARGIN_INTEREST, CashActivity
from app.models.sleeve import Sleeve
from app.services import plaid_reread
from app.services.plaid_link_service import PlaidLinkService
from tests.test_plaid import SECURITIES, FakePlaid, owner, plaid_keys  # noqa: F401  (fixtures)

USD = {"security_id": "s-usd", "ticker_symbol": "CUR:USD", "type": "cash", "name": "U S Dollar"}
FUNDS = {s["security_id"]: s for s in SECURITIES + [USD]}


def _cash(tid, day, sid, kind, subtype, amount, name):
    # Plaid: a positive amount is money out.
    return {"investment_transaction_id": tid, "account_id": "p-brk", "security_id": sid, "type": kind,
            "subtype": subtype, "date": day, "quantity": 0, "price": 0, "amount": amount, "fees": 0,
            "name": name}


ROWS = [
    _cash("m1", "2026-11-27", "s-usd", "fee", "miscellaneous fee", 42.10, "Interest charge"),
    _cash("w1", "2026-11-16", "s-aaa", "fee", "miscellaneous fee", 0.35, "Withholding"),
    _cash("f1", "2026-11-09", "s-usd", "fee", "interest", -0.04, "Fee"),
    _cash("a1", "2026-11-05", "s-usd", "fee", "miscellaneous fee", 12.00, "Advisory fee"),
    _cash("i1", "2026-11-30", None, "cash", "interest", -0.09, "Interest"),
]


def _types(batch):
    return {c.external_id.split(":", 1)[1]: (c.type, c.amount) for c in batch.cash}


def test_vanguards_names_say_what_a_fee_row_is():
    batch = plaid_reader.read_investment_transactions(ROWS, FUNDS)

    assert _types(batch) == {
        "m1": (MARGIN_INTEREST, D("-42.10")),
        "w1": ("WITHHOLDING", D("-0.35")),
        "f1": ("FEE", D("0.04")),  # a fee credited back, not interest earned
        "a1": ("FEE", D("-12.00")),  # any other name keeps its subtype's reading
        "i1": ("INTEREST", D("0.09")),
    }


def test_a_name_never_turns_money_moved_in_or_out_into_income():
    rows = [_cash("d1", "2026-11-05", "s-usd", "cash", "deposit", -500.0, "Fee")]
    [row] = plaid_reader.read_investment_transactions(rows, FUNDS).cash

    assert row.type == "CONTRIBUTION"


class Brokerage(FakePlaid):
    def __init__(self):
        super().__init__(accounts=[
            {"account_id": "p-brk", "name": "Brokerage Account", "mask": "4321",
             "type": "investment", "subtype": "brokerage", "balances": {"current": 1600.0}},
        ])

    def investment_transactions(self, access_token, start, end):
        answer = super().investment_transactions(access_token, start, end)
        answer["investment_transactions"] += [dict(r) for r in ROWS]
        answer["securities"] = list(FUNDS.values())
        return answer


def _stored(db, account):
    return {
        c.external_id: (c.type, c.amount, c.activity_date)
        for c in db.query(CashActivity).join(Sleeve).filter(Sleeve.account_id == account.id)
    }


def test_rows_stored_with_the_old_reading_are_retyped_and_nothing_else(db, owner, plaid_keys):
    plaid = Brokerage()
    service = PlaidLinkService(db, plaid)
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ])
    account = db.query(Account).filter(Account.client_id == owner.id).one()
    # As the old reader left them: margin interest and tax withheld as fees.
    for row in db.query(CashActivity).filter(CashActivity.external_id.in_(("plaid:m1", "plaid:w1"))):
        row.type = "FEE"
    db.commit()
    before = _stored(db, account)

    shown = plaid_reread.reread(db, PlaidLinkService(db, plaid), "4321")
    assert shown["accounts"][0]["changed"] == [
        {"from": "cash as FEE", "to": "cash as MARGIN_INTEREST", "symbol": "", "rows": 1},
        {"from": "cash as FEE", "to": "cash as WITHHOLDING", "symbol": "AAA", "rows": 1},
    ]
    assert _stored(db, account) == before  # nothing changed without apply

    plaid_reread.reread(db, PlaidLinkService(db, plaid), "4321", apply=True)
    after = _stored(db, account)
    assert after["plaid:m1"] == (MARGIN_INTEREST, *before["plaid:m1"][1:])
    assert after["plaid:w1"] == ("WITHHOLDING", *before["plaid:w1"][1:])
    assert {k: v for k, v in after.items() if k not in ("plaid:m1", "plaid:w1")} == {
        k: v for k, v in before.items() if k not in ("plaid:m1", "plaid:w1")
    }

    again = plaid_reread.reread(db, PlaidLinkService(db, plaid), "4321", apply=True)
    assert again["accounts"][0]["changed"] == [] and _stored(db, account) == after
