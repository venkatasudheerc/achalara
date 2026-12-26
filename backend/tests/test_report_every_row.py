"""A custodian's file: no row is ever dropped, and each income row keeps what it
is for tax.

Every account, ticker and figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

from app.connectors import plaid_reader
from app.models.account import Account
from app.models.brokerage_connection import BrokerageActivity
from app.models.cash_activity import CashActivity
from app.models.sleeve import Sleeve
from app.services import plaid_reread
from app.services.cash_activity_service import CashActivityService
from app.services.cash_ledger import CashLedger
from app.services.plaid_link_service import PlaidLinkService
from app.services.status_service import StatusService
from app.services.vanguard_report import NEEDS_A_LOOK, NEEDS_A_LOOK_ON_FILE, parse_rows
from tests.test_plaid import owner, plaid_keys  # noqa: F401  (fixtures)
from tests.test_vanguard_cash_names import FUNDS, Brokerage, _cash
from tests import test_vanguard_report
from tests.test_vanguard_report import _importer, _row, _sheet

account = test_vanguard_report.account  # the fixture


def _stored(db, ba):
    return {
        r.source_activity_id: r
        for r in db.query(BrokerageActivity).filter(BrokerageActivity.brokerage_account_id == ba.id)
    }


def _cash_rows(db, ba):
    return (
        db.query(CashActivity)
        .join(Sleeve, Sleeve.id == CashActivity.sleeve_id)
        .filter(Sleeve.account_id == ba.account_id)
        .all()
    )


ROWS = (
    _row("10/5/2026", "", "CASH", "Transfer (outgoing)", "CASH", amount="-$500.0000"),
    _row("10/6/2026", "AAA", "AAA FUND ETF", "Buy", "MARGIN", "10.0000", "$100.0000", "Free", "-$1,000.0000"),
    _row("12/15/2026", "AAA", "AAA FUND ETF", "Capital gain (LT)", "MARGIN", amount="$40.0000"),
    _row("12/15/2026", "AAA", "AAA FUND ETF", "Capital gain (ST)", "MARGIN", amount="$10.0000"),
    _row("12/16/2026", "AAA", "AAA FUND ETF", "Dividend", "MARGIN", amount="$20.0000"),
    _row("12/17/2026", "", "CASH", "Something new", "CASH", amount="$7.0000"),
)


def test_a_type_in_another_case_is_read_as_the_type_it_is(db, account):
    rows = parse_rows(_sheet(
        _row("10/5/2026", "", "CASH", "Transfer (outgoing)", "CASH", amount="-$500.0000"),
        _row("10/6/2026", "", "CASH", "  funds   RECEIVED ", "CASH", amount="$200.0000"),
    ))
    plan = _importer(db).plan(account, rows)

    assert [(c.type, c.amount) for _, c in plan.cash] == [("TRANSFER", D(-500)), ("CONTRIBUTION", D(200))]
    assert plan.needs_a_look == []


def test_capital_gains_are_income_kept_apart_from_dividends(db, account):
    ba = account
    ba.cash_balance = D(0)
    importer = _importer(db)
    importer.apply(ba, importer.plan(ba, parse_rows(_sheet(*ROWS))))

    kinds = {(c.type, c.tax_kind, c.amount) for c in _cash_rows(db, ba)}
    assert {
        ("TRANSFER", None, D(-500)),
        ("DIVIDEND", "cap_gain_lt", D(40)),
        ("DIVIDEND", "cap_gain_st", D(10)),
        ("DIVIDEND", "dividend_unsplit", D(20)),
    } == kinds
    # Returns count them as income, as a dividend is; the ledger never as a deposit.
    sleeves = [s for (s,) in db.query(Sleeve.id).filter(Sleeve.account_id == ba.account_id)]
    assert dict(CashActivityService(db).income_flows(sleeves)) == {
        date(2026, 12, 15): D(50), date(2026, 12, 16): D(20),
    }
    ledger = CashLedger(db, [ba])
    assert ledger.external == {date(2026, 10, 5): D(-500), date(2026, 12, 17): D(7)}


def test_a_row_it_cannot_read_is_kept_with_its_cash_and_shown(db, account):
    ba = account
    ba.cash_balance = D(0)
    importer = _importer(db)
    plan = importer.plan(ba, parse_rows(_sheet(*ROWS)))
    assert [r.kind for r in plan.needs_a_look] == ["Something new"]
    assert plan.skipped["needs a look"] == 1
    importer.apply(ba, plan)

    (kept,) = [r for r in _stored(db, ba).values() if r.outcome == NEEDS_A_LOOK]
    assert (kept.cash_amount, kept.is_external_flow, kept.payload["type"]) == (D(7), True, "Something new")
    assert not [c for c in _cash_rows(db, ba) if c.amount == D(7)]  # never a cash row of a type made up
    # Its cash moves the balance, as money in: never a gain.
    ledger = CashLedger(db, [ba])
    assert ledger.changes[date(2026, 12, 17)] == D(7) == ledger.external[date(2026, 12, 17)]

    status = StatusService(db).status()
    line = next(a for a in status["attention"] if "could not be read" in a)
    assert line.startswith("Pat Example — Brokerage Account: 1 row of a custodian's file")
    assert "Rows of a custodian's file could not be read and need a look." in status["alert_lines"]
    assert not any("Brokerage" in a for a in status["alert_lines"])


def test_a_row_it_cannot_read_whose_cash_a_feed_moved_keeps_none(db, account):
    ba = account
    db.add(BrokerageActivity(
        brokerage_account_id=ba.id, source_activity_id="plaid:x1", activity_date=date(2026, 12, 18),
        type="PLAID CASH/OTHER", outcome="cash", cash_amount=D(7), is_external_flow=True, payload={},
    ))
    db.commit()
    importer = _importer(db)
    plan = importer.plan(ba, parse_rows(_sheet(*ROWS)))
    importer.apply(ba, plan)

    (kept,) = [r for r in _stored(db, ba).values() if r.outcome.startswith(NEEDS_A_LOOK)]
    assert (kept.outcome, kept.cash_amount) == (NEEDS_A_LOOK_ON_FILE, D(0))


def test_the_same_file_again_adds_nothing(db, account):
    ba = account
    importer = _importer(db)
    rows = parse_rows(_sheet(*ROWS))
    importer.apply(ba, importer.plan(ba, rows))
    stored, cash = len(_stored(db, ba)), len(_cash_rows(db, ba))

    again = importer.plan(ba, rows)
    assert not again.trades and not again.cash and not again.retaxed
    assert [r.kind for r in again.needs_a_look] == ["Something new"] and again.looked_kept == {
        again.needs_a_look[0].line
    }
    importer.apply(ba, again)
    assert (len(_stored(db, ba)), len(_cash_rows(db, ba))) == (stored, cash)


def test_a_report_row_on_file_gets_its_tax_kind_from_the_same_file(db, account):
    ba = account
    importer = _importer(db)
    rows = parse_rows(_sheet(*ROWS))
    importer.apply(ba, importer.plan(ba, rows))
    for row in _cash_rows(db, ba):
        row.tax_kind = None  # as stored before it was kept
    db.commit()
    before = {c.id: (c.type, c.amount, c.activity_date) for c in _cash_rows(db, ba)}

    plan = importer.plan(ba, rows)
    assert len(plan.retaxed) == 3 and not plan.cash
    importer.apply(ba, plan)

    after = _cash_rows(db, ba)
    assert {c.id: (c.type, c.amount, c.activity_date) for c in after} == before
    assert {c.tax_kind for c in after} == {None, "cap_gain_lt", "cap_gain_st", "dividend_unsplit"}


def test_plaids_subtypes_say_what_a_row_is_for_tax():
    rows = [
        _cash("q1", "2026-11-02", "s-aaa", "cash", "qualified dividend", -5, "Dividend"),
        _cash("n1", "2026-11-02", "s-aaa", "cash", "non-qualified dividend", -4, "Dividend"),
        _cash("d1", "2026-11-02", "s-aaa", "cash", "dividend", -3, "Dividend"),
        _cash("l1", "2026-11-02", "s-aaa", "cash", "long-term capital gain", -2, "Capital gain"),
        _cash("s1", "2026-11-02", "s-aaa", "cash", "short-term capital gain", -1, "Capital gain"),
        _cash("r1", "2026-11-02", "s-aaa", "cash", "return of principal", -6, "Return"),
        _cash("i1", "2026-11-02", "s-usd", "cash", "interest", -0.5, "Interest"),
        _cash("t1", "2026-11-02", "s-aaa", "fee", "tax withheld", 0.3, "Tax"),
        _cash("m1", "2026-11-02", "s-usd", "fee", "margin expense", 9, "Margin"),
        _cash("m2", "2026-11-03", "s-usd", "fee", "miscellaneous fee", 8, "Interest charge"),
        _cash("f1", "2026-11-03", "s-usd", "fee", "account fee", 20, "Fee"),
        _cash("c1", "2026-11-03", "s-usd", "cash", "deposit", -100, "Deposit"),
    ]
    batch = plaid_reader.read_investment_transactions(rows, FUNDS)
    assert {c.external_id.split(":", 1)[1]: c.tax_kind for c in batch.cash} == {
        "q1": "qualified", "n1": "ordinary", "d1": "dividend_unsplit", "l1": "cap_gain_lt",
        "s1": "cap_gain_st", "r1": "return_of_capital", "i1": "interest", "t1": "foreign_tax",
        "m1": "margin_interest", "m2": "margin_interest", "f1": None, "c1": None,
    }


def test_reread_fills_a_stored_rows_tax_kind_and_nothing_else(db, owner, plaid_keys):  # noqa: F811
    plaid = Brokerage()
    service = PlaidLinkService(db, plaid)
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ])
    account = db.query(Account).filter(Account.client_id == owner.id).one()
    rows = db.query(CashActivity).join(Sleeve).filter(Sleeve.account_id == account.id).all()
    for row in rows:
        row.tax_kind = None  # stored before it was kept
    db.commit()
    before = {r.external_id: (r.type, r.amount, r.activity_date) for r in rows}

    plaid_reread.reread(db, PlaidLinkService(db, plaid), "4321", apply=True)
    after = db.query(CashActivity).join(Sleeve).filter(Sleeve.account_id == account.id).all()
    assert {r.external_id: (r.type, r.amount, r.activity_date) for r in after} == before
    assert {r.external_id: r.tax_kind for r in after if r.external_id in ("plaid:m1", "plaid:w1", "plaid:i1")} == {
        "plaid:m1": "margin_interest", "plaid:w1": "foreign_tax", "plaid:i1": "interest",
    }


def test_the_preview_says_which_rows_are_not_read_and_their_cash(db, account):
    import csv
    import io

    from app.services.account_import_service import AccountImportService

    out = io.StringIO()
    csv.writer(out).writerows([[c or "" for c in line] for line in _sheet(*ROWS)])
    service = AccountImportService(db)
    acct = db.get(Account, account.account_id)

    (row,) = service.preview(acct, "report.csv", out.getvalue().encode())["not_read"]
    assert (row["type"], row["amount"], row["on_file"], row["kept"]) == ("Something new", 7.0, False, False)
    service.apply(acct, "report.csv", out.getvalue().encode())
    (row,) = service.preview(acct, "report.csv", out.getvalue().encode())["not_read"]
    assert row["kept"] is True


def test_shares_moved_between_the_cash_and_margin_sides_are_not_activity():
    # The custodian moves a holding from one side of the account to the other as
    # two rows with shares and no money; neither is a row to look at.
    from app.services.vanguard_report import read_rows
    rows = parse_rows(_sheet(
        _row("11/17/2025", "XYZ", "XYZ CORP", "Transfer (Outgoing)", "CASH", "-12.5000"),
        _row("11/17/2025", "XYZ", "XYZ CORP", "Transfer (incoming)", "MARGIN", "12.5000"),
        _row("11/17/2025", "AAA", "AAA CORP", "Transfer (incoming)", "MARGIN", "3.0000"),
    ))
    trades, cash, _, skipped, look = read_rows(rows)
    assert not trades and not cash
    assert skipped["internal transfer"] == 2
    # A transfer with no twin on the other side is still kept for a look.
    assert [r.symbol for r in look] == ["AAA"]
