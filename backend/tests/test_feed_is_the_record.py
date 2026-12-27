"""From a feed's first day the feed is the account's record: a custodian's file
adds only what the feed cannot name (option trades and events, splits, mergers),
and before that day it brings the history. Every account, ticker and figure here
is invented.
"""
from datetime import date
from decimal import Decimal as D

from app.models.brokerage_connection import BrokerageActivity
from app.models.trade import Trade
from tests.test_account_imports import _base, _files, _report_xlsx
from tests.test_vanguard_report import account  # noqa: F401 - fixture

# The feed's first row is on 10 Oct 2026.
FEED_DAY = date(2026, 10, 10)

BEFORE = ("10/6/2026", "10/5/2026", "XYZ", "XYZ CORP", "Buy", "CASH",
          "10.0000", "$20.0000", "$0.0000", "-$200.0000")
AFTER = ("10/14/2026", "10/13/2026", "AAA", "AAA INC", "Buy", "CASH",
         "5.0000", "$40.0000", "$0.0000", "-$200.0000")
DIVIDEND = ("10/15/2026", "10/15/2026", "XYZ", "XYZ CORP", "Dividend", "CASH",
            "", "", "", "$3.0000")
OPTION = ("10/14/2026", "10/13/2026", "XYZ261120C00030000", "CALL XYZ", "Buy to open", "MARGIN",
          "1.0000", "$1.5000", "$1.0000", "-$151.0000")


def _feed_starts(db, account, day=FEED_DAY):
    db.add(BrokerageActivity(
        brokerage_account_id=account.id, source_activity_id="plaid:first", activity_date=day,
        type="PLAID CASH/DEPOSIT", outcome="cash", cash_amount=D("500"), payload={}))
    db.commit()


def _report():
    return _files(_report_xlsx(BEFORE, AFTER, DIVIDEND, OPTION), "report.xlsx")


def test_the_preview_leaves_the_feeds_days_to_the_feed(client, db, account):
    _feed_starts(db, account)
    body = client.post(_base(account, db) + "/preview", files=_report()).json()
    assert body["feed_from"] == FEED_DAY.isoformat()
    # The stock bought after the feed's first day and the dividend are the feed's.
    assert body["left_to_feed"] == 2
    assert (body["to_add_trades"], body["to_add_cash"]) == (2, 0)
    added = {t["symbol"] for d in body["days"] for t in d["trades"]}
    assert added == {"XYZ", "XYZ261120C00030000"}


def test_applying_adds_the_history_before_and_the_options_after(client, db, account):
    _feed_starts(db, account)
    done = client.post(_base(account, db), files=_report())
    assert done.status_code == 200, done.text
    symbols = {t.symbol for t in db.query(Trade).filter(Trade.external_id.startswith("vanguard:"))}
    assert symbols == {"XYZ", "XYZ261120C00030000"}
    assert not db.query(BrokerageActivity).filter(
        BrokerageActivity.source_activity_id.startswith("vanguard:"),
        BrokerageActivity.symbol == "AAA").count()


def test_with_no_feed_the_file_is_the_record(client, db, account):
    body = client.post(_base(account, db) + "/preview", files=_report()).json()
    assert (body["feed_from"], body["left_to_feed"]) == (None, 0)
    assert (body["to_add_trades"], body["to_add_cash"]) == (3, 1)


def test_a_plans_file_stays_its_record(client, db, account):
    # A 401(k)'s feed sends contributions rounded to three places, one row for
    # the file's several: its file is kept whole.
    account.plaid_subtype = "401k"
    _feed_starts(db, account)
    body = client.post(_base(account, db) + "/preview", files=_report()).json()
    assert (body["feed_from"], body["left_to_feed"]) == (None, 0)
    assert (body["to_add_trades"], body["to_add_cash"]) == (3, 1)
