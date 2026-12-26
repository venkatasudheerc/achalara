"""The daily Plaid refresh, and how far an account's record can be trusted."""
from datetime import date
from decimal import Decimal as D

from app.connectors.plaid_connector import PlaidError
from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount, BrokerageConnection
from app.models.cash_activity import CashActivity
from app.models.perf import DailyValuation
from app.models.sleeve import Sleeve
from app.services.account_health import account_health, cash_check, gap_details
from app.services.performance_build_service import PerformanceBuildService
from app.services.plaid_link_service import PlaidLinkService
from app.services.plaid_refresh_service import PlaidRefreshService
from tests.test_plaid import FakePlaid, owner, plaid_keys  # noqa: F401  (fixtures)

CHECKING = [
    {"account_id": "p-chk", "name": "Everyday Checking", "mask": "1111",
     "type": "depository", "subtype": "checking", "balances": {"current": 2500.0}},
]
TUESDAY = date(2026, 11, 17)


class NextDay(FakePlaid):
    """The morning after: one row changed, one removed, one new, and the
    balance moved by exactly those."""

    def __init__(self):
        super().__init__(accounts=[dict(CHECKING[0], balances={"current": 2449.58})])
        self.asked_with = None

    def transactions_sync(self, access_token, cursor=""):
        self.asked_with = cursor
        return {
            "added": [
                {"transaction_id": "b3", "account_id": "p-chk", "date": "2026-11-16",
                 "amount": 50.0, "name": "Grocer", "pending": False},
            ],
            "modified": [
                # The payroll was 2,000; the bank corrected it to 2,000.00 dated a day later.
                {"transaction_id": "b1", "account_id": "p-chk", "date": "2026-11-04",
                 "amount": -2000.0, "name": "Payroll, corrected", "pending": False},
            ],
            "removed": [{"transaction_id": "b2", "account_id": "p-chk"}],
            "next_cursor": "c2",
        }


def _link_checking(db, owner):
    service = PlaidLinkService(db, FakePlaid(accounts=CHECKING))
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ])
    login = db.query(BrokerageConnection).one()
    login.transactions_cursor = "c1"
    db.commit()
    return db.query(Account).filter(Account.client_id == owner.id).one(), login


def _cash_rows(db, account):
    return {
        c.external_id: c
        for c in db.query(CashActivity).join(Sleeve).filter(Sleeve.account_id == account.id)
    }


def test_the_refresh_applies_what_changed_and_was_removed_and_keeps_the_cursor(db, owner, plaid_keys):
    account, login = _link_checking(db, owner)
    assert set(_cash_rows(db, account)) == {"plaid:b1", "plaid:b2"}

    fake = NextDay()
    assert PlaidRefreshService(db, fake).refresh(login, TUESDAY) == "refreshed"

    assert fake.asked_with == "c1" and login.transactions_cursor == "c2"
    rows = _cash_rows(db, account)
    assert set(rows) == {"plaid:b1", "plaid:b3"}
    assert rows["plaid:b1"].activity_date == date(2026, 11, 4)
    assert rows["plaid:b3"].amount == D("-50.00")
    # The morning's balance is recorded as where Monday ended.
    monday = (
        db.query(DailyValuation)
        .filter(DailyValuation.account_id == account.id, DailyValuation.sleeve_id.is_(None),
                DailyValuation.as_of_date == date(2026, 11, 16))
        .one()
    )
    assert (monday.basis, monday.total_value) == ("observed", D("2449.58"))


def test_the_evening_refresh_brings_changes_in_but_records_no_day(db, owner, plaid_keys):
    account, login = _link_checking(db, owner)

    fake = NextDay()
    assert PlaidRefreshService(db, fake).refresh(login, TUESDAY, record=False) == "refreshed"

    # Transactions and the cursor are brought up to date ...
    assert set(_cash_rows(db, account)) == {"plaid:b1", "plaid:b3"}
    assert login.transactions_cursor == "c2" and login.status_checked_at is not None
    # ... but no day is observed: an evening balance is not where Monday ended.
    assert (
        db.query(DailyValuation)
        .filter(
            DailyValuation.account_id == account.id,
            DailyValuation.basis == "observed",
            DailyValuation.as_of_date == date(2026, 11, 16),
        )
        .count()
        == 0
    )


def test_the_evening_job_runs_monday_to_saturday_at_half_past_seven_eastern():
    from app.services import scheduler

    jobs = {entry[0]: entry for entry in scheduler._schedule()}
    trigger = jobs["plaid_refresh_evening"][2]
    fields = {f.name: str(f) for f in trigger.fields}
    assert (fields["day_of_week"], fields["hour"], fields["minute"]) == ("mon-sat", "19", "30")
    assert str(trigger.timezone) == "America/New_York"
    assert jobs["plaid_refresh"][2] is not trigger  # the morning run is its own job


def test_a_login_that_needs_signing_in_is_marked_and_left_alone(db, owner, plaid_keys):
    _, login = _link_checking(db, owner)

    class SignedOut(FakePlaid):
        def accounts(self, access_token):
            raise PlaidError("ITEM_LOGIN_REQUIRED", "Sign in again")

    assert PlaidRefreshService(db, SignedOut()).refresh(login, TUESDAY) == "needs signing in"
    assert login.status == "broken" and login.disabled_at is not None
    assert PlaidRefreshService(db, NextDay()).refresh_all(TUESDAY) == {}


def _record(db, account, day, cash):
    """The institution's figure for a day, in place of the rebuilt one, as a capture does."""
    db.query(DailyValuation).filter(
        DailyValuation.account_id == account.id, DailyValuation.as_of_date == day
    ).delete()
    db.add(DailyValuation(account_id=account.id, as_of_date=day, securities_value=D(0),
                          cash_value=D(cash), total_value=D(cash), basis="observed"))
    db.commit()


def test_cash_that_agrees_with_every_recorded_day_is_complete(db, owner, plaid_keys):
    account, _ = _link_checking(db, owner)
    # 2,500 now, less the 2,000 paid in on the 3rd, plus the fee on the 4th.
    _record(db, account, date(2026, 11, 2), "500.42")
    assert cash_check(db, account, date(2026, 12, 1))["state"] == "complete"
    assert account_health(db, account, date(2026, 12, 1))["state"] == "complete"


def test_a_recorded_day_the_history_does_not_reach_means_a_movement_is_missing(db, owner, plaid_keys):
    account, _ = _link_checking(db, owner)
    # The bank said 900 on the 5th; the history works back to 2,500 then.
    _record(db, account, date(2026, 11, 5), "900.00")

    later = cash_check(db, account, date(2026, 12, 1))
    assert (later["state"], later["last_differed"]) == ("incomplete", date(2026, 11, 5))
    health = account_health(db, account, date(2026, 12, 1))
    assert health["state"] == "incomplete" and health["download_from"] == date(2026, 11, 5)
    # Within a few days it may still be posting.
    assert cash_check(db, account, date(2026, 11, 7))["state"] == "provisional"

    # And the start is not worked back through the gap: nothing is assumed.
    PerformanceBuildService(db).rebuild_account(account.id)
    first = (
        db.query(DailyValuation.as_of_date)
        .filter(DailyValuation.account_id == account.id, DailyValuation.sleeve_id.is_(None))
        .order_by(DailyValuation.as_of_date)
        .first()[0]
    )
    assert first == date(2026, 11, 3)
    link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).one()
    assert link.reconciliation["opening_problems"] == [
        "cash differs from the institution's record on 2026-11-05"
    ]

    # Said once, with the cash: not a second fault at the start of the history.
    reasons = account_health(db, account, date(2026, 12, 1))["reasons"]
    assert reasons == [
        "Cash differs from the institution's record on 5 Nov 2026: a movement after it is missing.",
        "The start of the history is worked out once the cash agrees.",
    ]
    details = gap_details(db, account, date(2026, 12, 1))
    assert details["opening"] == [] and details["cash"]["last_differed"] == date(2026, 11, 5)


def test_a_login_that_needs_signing_in_is_repaired_in_place(db, owner, plaid_keys):
    """Signing in again keeps the same login (no new place on the plan), makes it
    active, and brings its accounts up to date at once."""
    account, login = _link_checking(db, owner)
    login.status = "broken"
    db.commit()

    from app.services.portal_service import PortalService

    (shown,) = PortalService(db, owner.id).accounts()
    assert shown["needs_sign_in"] is True and shown["login_id"] == login.id

    class Asked(NextDay):
        def link_token(self, client_user_id, redirect_uri="", webhook="", access_token="", select_accounts=False):
            self.update_mode_for = access_token
            return {"link_token": "link-update", "expiration": "2026-11-17T20:00:00Z"}

        def item(self, access_token):
            return {"item": {"error": None, "consent_expiration_time": None}}

    fake = Asked()
    service = PlaidLinkService(db, fake)
    assert service.repair_start(owner.id, login.id)["link_token"] == "link-update"
    assert fake.update_mode_for == "access-secret-123"

    assert service.repaired(owner.id, login.id, TUESDAY) == {"status": "active"}
    db.refresh(login)
    assert (login.status, login.disabled_at) == ("active", None)
    assert login.transactions_cursor == "c2"  # refreshed straight away
    assert db.query(BrokerageConnection).count() == 1  # the same login, no new place
    (shown,) = PortalService(db, owner.id).accounts()
    assert shown["needs_sign_in"] is False


def test_another_clients_login_cannot_be_repaired(db, owner, plaid_keys):
    import pytest as _pytest
    from app.models.client import Client
    from app.services.plaid_link_service import PlaidLinkError

    _, login = _link_checking(db, owner)
    stranger = Client(name="Sam Other", email="sam.other@example.com")
    db.add(stranger)
    db.commit()
    with _pytest.raises(PlaidLinkError) as refused:
        PlaidLinkService(db, FakePlaid()).repair_start(stranger.id, login.id)
    assert refused.value.status_code == 404


def _link_checking_at(db, owner, balance):
    """The checking account of ``_link_checking`` with the bank's balance today
    set: the history is 2,000 paid in and a 0.42 fee, so the opening works back
    to ``balance`` less 1,999.58."""
    accounts = [dict(CHECKING[0], balances={"current": balance})]
    service = PlaidLinkService(db, FakePlaid(accounts=accounts))
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ])
    return db.query(Account).filter(Account.client_id == owner.id).one()


def _opening(db, account):
    PerformanceBuildService(db).rebuild_account(account.id)
    link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).one()
    return link.reconciliation or {}


def test_cash_out_by_a_few_cents_is_rounding_and_the_account_still_opens(db, owner, plaid_keys):
    account = _link_checking_at(db, owner, 1999.50)  # works back to -0.08
    report = _opening(db, account)
    assert report["opening_problems"] == []
    assert report["opening_notes"] == ["cash works back to -0.08, read as nothing"]
    health = account_health(db, account, date(2026, 12, 1))
    assert health["state"] == "provisional"
    assert "rounding" in " ".join(health["reasons"])


def test_cash_out_by_more_than_rounding_still_opens_empty(db, owner, plaid_keys):
    account = _link_checking_at(db, owner, 1949.58)  # works back to -50.00
    report = _opening(db, account)
    assert report["opening_problems"] == ["cash works back to -50.00"]
    assert account_health(db, account, date(2026, 12, 1))["state"] == "incomplete"


def test_a_history_worth_less_than_nothing_is_incomplete(db, owner, plaid_keys):
    account, _ = _link_checking(db, owner)
    db.add(DailyValuation(account_id=account.id, as_of_date=date(2026, 10, 1), securities_value=D("-900"),
                          cash_value=D("100"), total_value=D("-800"), basis="reconstructed"))
    db.commit()
    health = account_health(db, account, date(2026, 12, 1))
    assert health["state"] == "incomplete"
    assert "less than nothing on 1 Oct 2026" in " ".join(health["reasons"])


def test_a_client_refreshes_their_own_logins_now_and_not_again_within_minutes(db, owner, plaid_keys):
    from app.services.plaid_link_service import PlaidLinkService as Links

    _, login = _link_checking(db, owner)
    login.status_checked_at = None
    db.commit()
    first = Links(db, NextDay()).refresh_mine(owner.id, TUESDAY)
    assert (first["refreshed"], first["up_to_date"]) == (1, 0)
    assert login.transactions_cursor == "c2"
    again = Links(db, NextDay()).refresh_mine(owner.id, TUESDAY)
    assert (again["refreshed"], again["up_to_date"]) == (0, 1)


def test_refresh_now_reaches_only_the_viewers_own_logins(db, owner, plaid_keys):
    from app.models.client import Client
    from app.services.plaid_link_service import PlaidLinkService as Links

    _link_checking(db, owner)
    stranger = Client(name="Sam Other", email="sam.other@example.com")
    db.add(stranger)
    db.commit()
    outcome = Links(db, NextDay()).refresh_mine(stranger.id, TUESDAY)
    assert outcome["refreshed"] + outcome["up_to_date"] + outcome["failed"] == 0


def _eastern(day, hour, minute=0):
    from zoneinfo import ZoneInfo
    from datetime import datetime as dt

    return dt(day.year, day.month, day.day, hour, minute, tzinfo=ZoneInfo("America/New_York"))


def test_only_an_early_weekday_morning_may_record_the_day_before():
    from app.services.plaid_refresh_service import records_a_day

    assert records_a_day(_eastern(date(2026, 11, 17), 6, 30))      # Tuesday morning
    assert records_a_day(_eastern(date(2026, 11, 21), 9, 29))      # Saturday, just before the open
    assert not records_a_day(_eastern(date(2026, 11, 17), 9, 30))  # the market opens
    assert not records_a_day(_eastern(date(2026, 11, 17), 19, 30))  # the evening
    assert not records_a_day(_eastern(date(2026, 11, 16), 7, 0))   # Monday morning: the weekend
    assert not records_a_day(_eastern(date(2026, 11, 22), 7, 0))   # Sunday


def _observed_on(db, account, day):
    return (
        db.query(DailyValuation)
        .filter(DailyValuation.account_id == account.id, DailyValuation.basis == "observed",
                DailyValuation.as_of_date == day)
        .count()
    )


def test_refresh_now_in_the_evening_brings_changes_in_and_records_no_day(db, owner, plaid_keys):
    from app.services.plaid_link_service import PlaidLinkService as Links

    account, login = _link_checking(db, owner)
    login.status_checked_at = None
    db.commit()
    Links(db, NextDay()).refresh_mine(owner.id, TUESDAY, now=_eastern(TUESDAY, 19, 30))
    assert login.transactions_cursor == "c2"
    assert _observed_on(db, account, date(2026, 11, 16)) == 0


def test_refresh_now_in_the_morning_records_the_day_before(db, owner, plaid_keys):
    from app.services.plaid_link_service import PlaidLinkService as Links

    account, login = _link_checking(db, owner)
    login.status_checked_at = None
    db.commit()
    Links(db, NextDay()).refresh_mine(owner.id, TUESDAY, now=_eastern(TUESDAY, 7, 0))
    assert _observed_on(db, account, date(2026, 11, 16)) == 1


# A bank or card moves on any day; the record's days are market days.
SATURDAY_CHARGE = {"transaction_id": "b9", "account_id": "p-chk", "date": "2026-11-28",
                   "amount": 100.00, "name": "Cinema", "pending": False}


class WeekendCharge(FakePlaid):
    """The bank's rows with a charge on Saturday 28 Nov, which the balance holds."""

    def __init__(self):
        super().__init__(accounts=CHECKING)

    def transactions_sync(self, access_token, cursor=""):
        answer = super().transactions_sync(access_token, cursor)
        return dict(answer, added=answer["added"] + [SATURDAY_CHARGE])


def _linked_on(db, owner, today):
    service = PlaidLinkService(db, WeekendCharge())
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": found["accounts"][0]["link_id"], "action": "new"},
    ], today=today)
    return db.query(Account).filter(Account.client_id == owner.id).one()


def _observed_days(db, account):
    return [
        (row.as_of_date, row.total_value)
        for row in db.query(DailyValuation)
        .filter(DailyValuation.account_id == account.id, DailyValuation.sleeve_id.is_(None),
                DailyValuation.basis == "observed")
        .order_by(DailyValuation.as_of_date)
    ]


def test_a_balance_read_on_a_weekend_is_not_filed_under_friday(db, owner, plaid_keys):
    # Linked on Sunday 29 Nov: the balance already holds Saturday's charge, so
    # under Friday the charge would look like a movement missing after it.
    account = _linked_on(db, owner, date(2026, 11, 29))
    assert _observed_days(db, account) == []
    assert cash_check(db, account, date(2026, 12, 1)) is None  # no recorded day to differ
    assert account_health(db, account, date(2026, 12, 1))["state"] == "complete"


def test_a_balance_read_on_a_weekday_is_that_days(db, owner, plaid_keys):
    account = _linked_on(db, owner, date(2026, 12, 1))  # a Tuesday
    assert _observed_days(db, account) == [(date(2026, 12, 1), D("2500.00"))]
    assert cash_check(db, account, date(2026, 12, 2))["state"] == "complete"


def test_a_refresh_on_a_monday_records_no_bank_day(db, owner, plaid_keys):
    # The command-line refresh can run on any day. Monday morning's balance is
    # where Sunday ended, which is not a market day: Friday is left as it was.
    account, login = _link_checking(db, owner)
    before = _observed_days(db, account)
    assert PlaidRefreshService(db, NextDay()).refresh(login, date(2026, 11, 30)) == "refreshed"
    assert login.transactions_cursor == "c2"
    assert _observed_days(db, account) == before
