"""Bank and card transactions not posted yet: kept beside the record, shown, never counted."""
from datetime import date
from decimal import Decimal as D

from app.models.brokerage_connection import BrokerageAccount, PendingActivity
from app.services.account_health import account_health
from app.services.plaid_refresh_service import PlaidRefreshService
from app.services.portal_service import PortalService
from tests.test_plaid import FakePlaid, owner, plaid_keys  # noqa: F401  (fixtures)
from tests.test_plaid_refresh import CHECKING, _cash_rows, _link_checking

TUESDAY = date(2026, 11, 17)
# A posted balance of 2,500 and a payroll of 300 the bank lets be spent already.
WITH_PENDING = [dict(CHECKING[0], balances={"current": 2500.0, "available": 2800.0})]
PAYROLL = {"transaction_id": "p1", "account_id": "p-chk", "date": "2026-11-16",
           "amount": -300.0, "name": "ACH CREDIT PAYROLL 1234567890", "pending": True}
COFFEE = {"transaction_id": "p2", "account_id": "p-chk", "date": "2026-11-16",
          "amount": 4.5, "merchant_name": "Corner Cafe", "name": "CAFE", "pending": True}


class Sync(FakePlaid):
    """One morning's /transactions/sync, as given."""

    def __init__(self, added=(), modified=(), removed=(), balances=None):
        super().__init__(accounts=[dict(CHECKING[0], balances=balances or {"current": 2500.0, "available": 2800.0})])
        self.page = {"added": list(added), "modified": list(modified),
                     "removed": list(removed), "next_cursor": "c2"}

    def transactions_sync(self, access_token, cursor=""):
        return self.page


def _pending(db):
    return {p.transaction_id: p for p in db.query(PendingActivity)}


def test_pending_rows_are_kept_and_the_available_balance_beside_the_record(db, owner, plaid_keys):
    account, login = _link_checking(db, owner)
    before = set(_cash_rows(db, account))

    PlaidRefreshService(db, Sync(added=[PAYROLL, COFFEE])).refresh(login, TUESDAY)

    rows = _pending(db)
    assert set(rows) == {"p1", "p2"}
    assert rows["p1"].amount == D("300.00") and rows["p1"].activity_date == date(2026, 11, 16)
    assert rows["p2"].amount == D("-4.50") and rows["p2"].description == "Corner Cafe"
    # Nothing of it reaches the record: no cash row, and the balance stays the posted one.
    assert set(_cash_rows(db, account)) == before
    link = db.query(BrokerageAccount).one()
    assert link.cash_balance == D("2500.00") and link.available_balance == D("2800.00")
    assert account_health(db, account, TUESDAY)["state"] == "complete"


def test_a_pending_row_goes_when_it_posts_or_is_dropped(db, owner, plaid_keys):
    account, login = _link_checking(db, owner)
    PlaidRefreshService(db, Sync(added=[PAYROLL, COFFEE])).refresh(login, TUESDAY)

    posted = dict(PAYROLL, transaction_id="b9", pending=False, pending_transaction_id="p1")
    PlaidRefreshService(db, Sync(added=[posted], removed=[{"transaction_id": "p2", "account_id": "p-chk"}],
                                 balances={"current": 2800.0, "available": 2800.0})).refresh(login, date(2026, 11, 18))

    assert _pending(db) == {}
    assert "plaid:b9" in _cash_rows(db, account)


def test_a_changed_pending_row_takes_its_new_amount(db, owner, plaid_keys):
    _, login = _link_checking(db, owner)
    PlaidRefreshService(db, Sync(added=[COFFEE])).refresh(login, TUESDAY)

    tipped = dict(COFFEE, amount=5.5)
    PlaidRefreshService(db, Sync(modified=[tipped])).refresh(login, date(2026, 11, 18))

    assert _pending(db)["p2"].amount == D("-5.50")


def test_the_portal_lists_pending_rows_apart_and_counts_them_nowhere(db, owner, plaid_keys):
    account, login = _link_checking(db, owner)
    service = PortalService(db, owner.id)
    posted = service.activity()
    PlaidRefreshService(db, Sync(added=[PAYROLL, COFFEE])).refresh(login, TUESDAY)

    listed = PortalService(db, owner.id).activity()
    assert {(p["amount"], p["detail"]) for p in listed["pending"]} == {
        (300.0, "ACH CREDIT PAYROLL"), (-4.5, "Corner Cafe"),
    }
    # Long numbers are never shown.
    assert all("1234567890" not in (p["detail"] or "") for p in listed["pending"])
    assert (listed["money_in"], listed["money_out"], listed["total"]) == (
        posted["money_in"], posted["money_out"], posted["total"],
    )
    assert listed["accounts"][0]["pending"] == 2
    # Narrowed to trades, a symbol or a past period, they are not listed.
    assert PortalService(db, owner.id).activity(show="trades")["pending"] == []
    assert PortalService(db, owner.id).activity(query="XYZ")["pending"] == []
    assert PortalService(db, owner.id).activity(end=date(2026, 11, 15))["pending"] == []

    (shown,) = PortalService(db, owner.id).accounts()
    assert shown["available"] == 2800.0
    assert shown["pending"] == {"money_in": 300.0, "money_out": 4.5, "count": 2}
    assert shown["cash"] == 2500.0  # the posted balance, as before


def test_an_account_with_only_pending_rows_in_the_period_is_listed(db, owner, plaid_keys):
    account, login = _link_checking(db, owner)
    PlaidRefreshService(db, Sync(added=[PAYROLL])).refresh(login, TUESDAY)

    listed = PortalService(db, owner.id).activity(start=date(2026, 11, 10))
    assert [(a["account_id"], a["total"], a["pending"]) for a in listed["accounts"]] == [(account.id, 0, 1)]
    assert len(listed["pending"]) == 1


def test_an_account_with_nothing_pending_says_none(db, owner, plaid_keys):
    _link_checking(db, owner)
    (shown,) = PortalService(db, owner.id).accounts()
    assert shown["pending"] is None and shown["available"] is None


def test_the_first_pull_keeps_what_is_pending(db, owner, plaid_keys):
    from app.services.plaid_link_service import PlaidLinkService

    class FirstSync(FakePlaid):
        def transactions_sync(self, access_token, cursor=""):
            page = super().transactions_sync(access_token, cursor)
            return dict(page, added=page["added"] + [PAYROLL])

    service = PlaidLinkService(db, FirstSync(accounts=WITH_PENDING))
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ])
    assert set(_pending(db)) == {"p1"}
    assert db.query(BrokerageAccount).one().available_balance == D("2800.00")
