"""A cash management account's sweeps: moves within the account, not money in or out.

Each movement comes twice: the money itself and its sweep to or from the partner
bank behind the account. Only Plaid's "cash management" accounts are read so;
checking, savings and cards keep every row. Every figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

from app.connectors import plaid_reader
from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount, BrokerageActivity, PendingActivity
from app.models.cash_activity import CashActivity
from app.models.perf import DailyValuation
from app.models.sleeve import Sleeve
from app.services import bank_sweeps
from app.services.account_health import _past_timing, cash_check
from app.services.plaid_link_service import PlaidLinkService
from tests.test_plaid import FakePlaid, owner, plaid_keys  # noqa: F401  (fixtures)

CASH_PLUS = [
    {"account_id": "p-cm", "name": "Cash Plus", "mask": "4242", "type": "depository",
     "subtype": "cash management", "balances": {"current": 1500.0}},
]


def _row(tid, day, amount, name, **more):
    # Plaid: a positive amount is money out.
    return dict({"transaction_id": tid, "account_id": "p-cm", "date": day,
                 "amount": amount, "name": name, "pending": False}, **more)


ROWS = [
    _row("s1", "2026-11-02", -1000.0, "Funds Received"),
    _row("s2", "2026-11-02", 1000.0, "Sweep in"),
    _row("s3", "2026-11-05", 300.0, "Withdrawal"),
    _row("s4", "2026-11-05", -300.0, "Sweep out"),
    _row("s5", "2026-11-06", -2.5, "Interest"),
    _row("s6", "2026-11-06", 2.5, "Reinvestment"),
    # A payment whose name merely starts with the word is still money in.
    _row("s7", "2026-11-06", -50.0, "Sweepstakes Prize"),
]
MONEY = {"plaid:s1", "plaid:s3", "plaid:s5", "plaid:s7"}
SWEEPS = {"plaid:s2", "plaid:s4", "plaid:s6"}


class Sweeps(FakePlaid):
    def __init__(self, accounts=CASH_PLUS):
        super().__init__(accounts=accounts)

    def transactions_sync(self, access_token, cursor=""):
        return {"added": [dict(r) for r in ROWS], "modified": [], "removed": [], "next_cursor": "c1"}


def _link(db, owner, accounts=CASH_PLUS):
    service = PlaidLinkService(db, Sweeps(accounts))
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ])
    return db.query(Account).filter(Account.client_id == owner.id).one()


def _cash_rows(db, account):
    return {
        c.external_id: c
        for c in db.query(CashActivity).join(Sleeve).filter(Sleeve.account_id == account.id)
    }


def test_the_reader_sets_sweeps_and_reinvestment_aside_and_counts_them():
    batch = plaid_reader.read_bank_transactions(ROWS, cash_management=True)

    assert {c.external_id for c in batch.cash} == MONEY
    assert batch.skipped == {"sweep": 3}
    set_aside = {r.source_id: r for r in batch.raw if r.outcome == plaid_reader.SWEEP}
    assert set(set_aside) == SWEEPS
    assert all(r.cash_amount == 0 and not r.is_external_flow for r in set_aside.values())


def test_any_other_account_keeps_every_row_whatever_its_name():
    batch = plaid_reader.read_bank_transactions(ROWS)

    assert {c.external_id for c in batch.cash} == MONEY | SWEEPS
    assert "sweep" not in batch.skipped
    assert not plaid_reader.is_cash_management("checking")
    assert plaid_reader.is_cash_management("Cash Management")


def test_a_pending_sweep_is_not_pending_money():
    rows = [_row("p1", "2026-11-09", -40.0, "Funds Received", pending=True),
            _row("p2", "2026-11-09", 40.0, "Sweep", pending=True)]

    assert [p.transaction_id for p in plaid_reader.read_pending(rows, cash_management=True)] == ["p1"]
    assert [p.transaction_id for p in plaid_reader.read_pending(rows)] == ["p1", "p2"]


def test_a_linked_cash_management_account_keeps_only_the_money(db, owner, plaid_keys):
    account = _link(db, owner)

    assert db.query(BrokerageAccount).one().plaid_subtype == "cash management"
    assert set(_cash_rows(db, account)) == MONEY
    stored = {r.source_activity_id: r.outcome for r in db.query(BrokerageActivity)}
    assert {k for k, v in stored.items() if v == plaid_reader.SWEEP} == SWEEPS


def test_a_checking_account_with_the_same_rows_keeps_them_all(db, owner, plaid_keys):
    checking = [dict(CASH_PLUS[0], name="Everyday Checking", subtype="checking")]
    account = _link(db, owner, checking)

    assert set(_cash_rows(db, account)) == MONEY | SWEEPS
    # And the repair does not look at it.
    assert bank_sweeps.repair(db)["accounts"] == []


def _observe(db, account, day, cash):
    """The bank's balance for ``day``, over any day the linking rebuilt."""
    row = db.query(DailyValuation).filter(
        DailyValuation.account_id == account.id, DailyValuation.sleeve_id.is_(None),
        DailyValuation.as_of_date == day,
    ).first() or DailyValuation(account_id=account.id, as_of_date=day)
    row.securities_value, row.cash_value, row.total_value, row.basis = 0, cash, cash, "observed"
    db.add(row)
    db.commit()


def test_an_account_whose_cash_runs_a_day_apart_from_its_dates_agrees(db, owner, plaid_keys):
    account = _link(db, owner)
    # The history on file works back from 1,500 today: 1,747.50 on 3 and 4 Nov,
    # 1,447.50 after the withdrawal dated 5 Nov. The bank's 4 Nov balance already
    # held that withdrawal; the days either side agree.
    _observe(db, account, date(2026, 11, 3), D("1747.50"))
    _observe(db, account, date(2026, 11, 4), D("1447.50"))
    _observe(db, account, date(2026, 11, 5), D("1447.50"))
    later = date(2026, 12, 1)

    # Any kind of account: a brokerage's settlement-fund dividend dated the last
    # day of the month shows in its cash the next.
    for kind in ("cash", "taxable", "retirement"):
        account.kind = kind
        db.commit()
        assert cash_check(db, account, later)["state"] == "complete"


def test_a_difference_back_to_the_first_day_is_still_a_gap(db, owner, plaid_keys):
    account = _link(db, owner)
    account.kind = "taxable"
    # 5 Nov agrees, but 3 and 4 Nov are 100 out: nothing before them agrees, so
    # a movement between 4 and 5 Nov is missing.
    _observe(db, account, date(2026, 11, 3), D("1847.50"))
    _observe(db, account, date(2026, 11, 4), D("1847.50"))
    _observe(db, account, date(2026, 11, 5), D("1447.50"))

    check = cash_check(db, account, date(2026, 12, 1))
    assert check["state"] == "incomplete" and check["last_differed"] == date(2026, 11, 4)


def test_only_a_short_run_with_agreeing_days_on_both_sides_is_timing():
    days = [date(2026, 11, d) for d in (2, 3, 4, 5, 6, 9, 10, 11, 12, 13)]
    recorded = [(d, D(0)) for d in days]

    # Agreeing on 3 and 9 Nov, differing between: timing.
    assert _past_timing(recorded, [date(2026, 11, 4), date(2026, 11, 5), date(2026, 11, 6)]) == []
    # Differing back to the first day recorded: a movement is missing.
    assert _past_timing(recorded, days[:2]) == days[:2]
    # Differing on the last day, with nothing after to agree: kept.
    assert _past_timing(recorded, [days[-1]]) == [days[-1]]
    # A run wider than TIMING_DAYS: kept.
    wide = [date(2026, 11, d) for d in (4, 5, 6, 9)]
    assert _past_timing(recorded, wide) == wide


def test_the_repair_sets_aside_sweeps_stored_as_money(db, owner, plaid_keys):
    account = _link(db, owner)
    # As rows read before the rule were stored: the sweeps counted as money too.
    sleeve_id = db.query(Sleeve.id).filter(Sleeve.account_id == account.id).first()[0]
    link = db.query(BrokerageAccount).one()
    for record in db.query(BrokerageActivity).filter(BrokerageActivity.source_activity_id.in_(SWEEPS)):
        amount = -D(str(record.payload["amount"]))
        record.outcome, record.cash_amount, record.is_external_flow = "cash", amount, True
        db.add(CashActivity(sleeve_id=sleeve_id, activity_date=record.activity_date,
                            type="WITHDRAWAL", amount=amount, external_id=record.source_activity_id))
    db.add(PendingActivity(brokerage_account_id=link.id, transaction_id="p2",
                           activity_date=date(2026, 11, 9), amount=D("-40"), description="Sweep"))
    db.commit()
    assert set(_cash_rows(db, account)) == MONEY | SWEEPS

    shown = bank_sweeps.repair(db)
    assert shown["accounts"][0]["rows"] == 3 and shown["accounts"][0]["pending"] == 1
    assert set(_cash_rows(db, account)) == MONEY | SWEEPS  # showing changes nothing

    done = bank_sweeps.repair(db, apply=True)
    assert done["rebuilt"] == 1
    assert set(_cash_rows(db, account)) == MONEY
    assert db.query(PendingActivity).count() == 0
    outcomes = {r.source_activity_id: (r.outcome, r.cash_amount) for r in db.query(BrokerageActivity)}
    assert all(outcomes[s] == (plaid_reader.SWEEP, 0) for s in SWEEPS)
    # Safe to repeat.
    assert bank_sweeps.repair(db, apply=True)["accounts"] == []


def _as_fund_dividend(db, account):
    """Read the 2.50 dated 6 Nov as the cash fund's own dividend, as a brokerage
    account's month-end settlement-fund dividend is."""
    row = _cash_rows(db, account)["plaid:s5"]
    row.type, row.symbol = "DIVIDEND", "XYZXX"
    account.kind = "taxable"
    db.commit()


def test_income_shown_a_day_late_on_the_first_day_compared_agrees(db, owner, plaid_keys):
    account = _link(db, owner)
    _as_fund_dividend(db, account)
    # The history works back to 1,500 at the close of 6 Nov, which holds the 2.50
    # dividend dated that day. The institution's 6 Nov figure, the first one
    # compared, does not have it yet (as a settlement fund's month-end dividend
    # shows the next morning); 9 Nov agrees.
    _observe(db, account, date(2026, 11, 6), D("1497.50"))
    _observe(db, account, date(2026, 11, 9), D("1500.00"))

    assert cash_check(db, account, date(2026, 12, 1))["state"] == "complete"


def test_a_figure_off_the_days_income_is_still_a_gap(db, owner, plaid_keys):
    account = _link(db, owner)
    _as_fund_dividend(db, account)
    # Ten cents from the close less the dividend: more than the cent of rounding allowed.
    _observe(db, account, date(2026, 11, 6), D("1497.40"))
    _observe(db, account, date(2026, 11, 9), D("1500.00"))

    check = cash_check(db, account, date(2026, 12, 1))
    assert check["state"] == "incomplete" and check["last_differed"] == date(2026, 11, 6)


def test_the_same_amount_missing_on_a_day_with_no_income_is_still_a_gap(db, owner, plaid_keys):
    account = _link(db, owner)
    _as_fund_dividend(db, account)
    # 5 Nov has no income on file; 2.50 short of its close is a movement missing.
    _observe(db, account, date(2026, 11, 5), D("1445.00"))
    _observe(db, account, date(2026, 11, 9), D("1500.00"))

    check = cash_check(db, account, date(2026, 12, 1))
    assert check["state"] == "incomplete" and check["last_differed"] == date(2026, 11, 5)
