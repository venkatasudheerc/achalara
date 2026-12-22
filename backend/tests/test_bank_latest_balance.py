"""A bank or card account is worth its latest balance, not its last recorded day.

Days are recorded on market-day mornings only, so after a payday or over a
weekend the last recorded day can be days behind the bank. The latest refresh
already read the newer balance; it is the account's value now. Every figure here
is invented.
"""
from datetime import datetime, timezone
from decimal import Decimal as D

from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount
from app.services.plaid_link_service import PlaidLinkService
from app.services.portal_service import PortalService
from tests.test_plaid import FakePlaid, owner, plaid_keys  # noqa: F401  (fixtures)


def _link_all(db, owner):
    service = PlaidLinkService(db, FakePlaid())
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": a["link_id"], "action": "new"} for a in found["accounts"]
    ])
    return {a.last_four: a for a in db.query(Account).filter(Account.client_id == owner.id)}


def test_a_bank_and_a_card_are_worth_their_latest_balance(db, owner, plaid_keys):  # noqa: F811
    accounts = _link_all(db, owner)
    read_at = datetime(2026, 3, 8, 4, 30, tzinfo=timezone.utc)
    # A later refresh read newer balances than any recorded day holds: a payday
    # landed in the checking account and the card was paid down.
    for last_four, balance in (("1111", D("2819.50")), ("2222", D("-120.00"))):
        link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == accounts[last_four].id).one()
        link.cash_balance, link.cash_balance_at = balance, read_at
    db.commit()

    shown = {a["number_last4"]: a for a in PortalService(db, owner.id).accounts()}
    assert shown["1111"]["value"] == 2819.50
    assert shown["2222"]["value"] == -120.00  # still what is owed
    assert shown["1111"]["balance_at"].replace(tzinfo=None) == read_at.replace(tzinfo=None)  # SQLite keeps no zone
    # The record is untouched: its last day still says what it said.
    assert shown["1111"]["recorded_value"] != 2819.50


def test_an_investment_account_is_valued_as_before(db, owner, plaid_keys):  # noqa: F811
    accounts = _link_all(db, owner)
    link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == accounts["4321"].id).one()
    link.cash_balance = D("999999")  # its cash is part of its holdings' day, not its value
    db.commit()

    shown = {a["number_last4"]: a for a in PortalService(db, owner.id).accounts()}
    assert shown["4321"]["balance_at"] is None
    assert shown["4321"]["value"] != 999999
