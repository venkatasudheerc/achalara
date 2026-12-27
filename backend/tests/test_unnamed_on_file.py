"""A feed trade with no symbol and the custodian's file row naming it count its cash
once, whichever arrives first. Every account, ticker and figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

from app.connectors.models import ActivityBatch, RawActivity
from app.models.brokerage_connection import BrokerageActivity
from app.services import unnamed_trades
from app.services.connection_service import ON_FILE, ConnectionService
from tests.test_account_imports import _base, _files, _report_xlsx
from tests.test_vanguard_report import account  # noqa: F401 - fixture

UNNAMED = dict(type="PLAID BUY/BUY", outcome="skipped:unreadable", symbol=None)


def _feed_row(db, account, source_id, day, cash):
    db.add(BrokerageActivity(
        brokerage_account_id=account.id, source_activity_id=source_id, activity_date=day,
        cash_amount=D(cash), payload={"amount": float(-D(cash))}, **UNNAMED))
    db.commit()


def _feed(db, source_id):
    row = db.query(BrokerageActivity).filter(BrokerageActivity.source_activity_id == source_id).one()
    return row.outcome, row.cash_amount


# An option opened, then later an assignment with no amount listed first: the
# file is read newest last, and a row with no amount must not end the matching.
ASSIGNED = ("10/2/2026", "10/1/2026", "XYZ261016P00010000", "PUT XYZ", "Assignment", "SHORT",
            "1.0000", "", "", "")
OPENED = ("10/7/2026", "10/6/2026", "XYZ261120C00020000", "CALL XYZ", "Buy to open", "MARGIN",
          "2.0000", "$1.5000", "$1.0000", "-$301.0000")


def test_an_upload_names_a_feed_trade_after_one_with_no_amount(client, db, account):
    _feed_row(db, account, "plaid:u1", date(2026, 10, 6), "-301.00")
    done = client.post(_base(account, db), files=_files(_report_xlsx(ASSIGNED, OPENED), "report.xlsx"))
    assert done.status_code == 200, done.text
    assert _feed(db, "plaid:u1") == (ON_FILE, D("0"))


def test_a_feed_trade_arriving_after_the_file_is_named_too(client, db, account):
    done = client.post(_base(account, db), files=_files(_report_xlsx(OPENED), "report.xlsx"))
    assert done.status_code == 200, done.text
    late = RawActivity(source_id="plaid:u2", type="PLAID BUY/BUY", occurred_on=date(2026, 10, 7),
                       symbol=None, outcome="skipped:unreadable", cash_amount=D("-301.00"),
                       is_external_flow=False, payload={"amount": 301.0})
    ConnectionService(db, connector=object()).ingest_batch(
        account, ActivityBatch(trades=[], cash=[], raw=[late], skipped={}, security_type_sources={}))
    assert _feed(db, "plaid:u2") == (ON_FILE, D("0"))
    # Read again by a later refresh, it stays taken back.
    ConnectionService(db, connector=object()).ingest_batch(
        account, ActivityBatch(trades=[], cash=[], raw=[late], skipped={}, security_type_sources={}))
    assert _feed(db, "plaid:u2") == (ON_FILE, D("0"))


def test_one_file_row_names_one_feed_trade_only(client, db, account):
    done = client.post(_base(account, db), files=_files(_report_xlsx(OPENED), "report.xlsx"))
    assert done.status_code == 200, done.text
    _feed_row(db, account, "plaid:a", date(2026, 10, 6), "-301.00")
    _feed_row(db, account, "plaid:b", date(2026, 10, 7), "-301.00")

    result = unnamed_trades.repair(db, apply=True)
    assert len(result["rows"]) == 1 and result["rebuilt"] == 1
    # The nearer by date is named; the other is a trade the file does not have.
    assert _feed(db, "plaid:a") == (ON_FILE, D("0"))
    assert _feed(db, "plaid:b") == ("skipped:unreadable", D("-301.00"))
    assert unnamed_trades.repair(db, apply=True)["rows"] == []


def test_the_repair_shows_before_it_writes(client, db, account):
    done = client.post(_base(account, db), files=_files(_report_xlsx(OPENED), "report.xlsx"))
    assert done.status_code == 200, done.text
    # Stored with its cash beside the file's row, as before the fix.
    _feed_row(db, account, "plaid:old", date(2026, 10, 6), "-301.00")

    shown = unnamed_trades.repair(db, apply=False)
    assert [r["date"] for r in shown["rows"]] == [date(2026, 10, 6)] and shown["rebuilt"] == 0
    assert _feed(db, "plaid:old") == ("skipped:unreadable", D("-301.00"))
    unnamed_trades.repair(db, apply=True)
    assert _feed(db, "plaid:old") == (ON_FILE, D("0"))


def test_a_feed_trade_the_file_does_not_have_keeps_its_cash(client, db, account):
    _feed_row(db, account, "plaid:u3", date(2026, 10, 6), "-299.00")
    done = client.post(_base(account, db), files=_files(_report_xlsx(OPENED), "report.xlsx"))
    assert done.status_code == 200, done.text
    assert _feed(db, "plaid:u3") == ("skipped:unreadable", D("-299.00"))
