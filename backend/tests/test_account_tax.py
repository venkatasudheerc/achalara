"""How each account is taxed: each year, only when money is taken out, or not at all.

An account's kind says what it is for; the tax rule is the institution's
subtype where it names one, else the kind and name. Every name here is invented.
"""
from types import SimpleNamespace

import pytest

from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount
from app.services.account_tax import DEFERRED, TAX_FREE, TAXABLE, tax_treatment
from app.services.plaid_link_service import PlaidLinkService
from app.services.portal_service import PortalService
from tests.test_plaid import FakePlaid, owner, plaid_keys  # noqa: F401  (fixtures)


def _account(name, kind=None):
    return SimpleNamespace(name=name, kind=kind)


@pytest.mark.parametrize("subtype, name, kind, expected", [
    # The institution's subtype decides where it names a tax rule…
    ("401k", "Example Co 401(k) Plan", "retirement", DEFERRED),
    ("ira", "Rollover IRA", "retirement", DEFERRED),
    ("roth", "Roth IRA Brokerage Account", "retirement", TAX_FREE),
    ("529", "Example State 529 Plan", "kids", TAX_FREE),
    ("utma", "UTMA Brokerage Account", "kids", TAXABLE),
    ("hsa", "Health Savings Account", None, TAX_FREE),
    # …even when the kind chosen for the account says otherwise.
    ("529", "College fund", "taxable", TAX_FREE),
    # "brokerage" names no tax rule: the kind and the name decide.
    ("brokerage", "Individual Brokerage Account", "taxable", TAXABLE),
    ("brokerage", "Brokerage Account held for Sam", "kids", TAXABLE),
    (None, "Roth IRA", "retirement", TAX_FREE),
    (None, "Traditional IRA", "retirement", DEFERRED),
    (None, "Coverdell ESA", "kids", TAX_FREE),
    (None, "Custodial Account", "kids", TAXABLE),
    (None, "Everyday Checking", "checking", TAXABLE),  # its interest is taxed
    (None, "Rewards Card", "credit_card", None),
    (None, "Home loan", "mortgage", None),
])
def test_treatment(subtype, name, kind, expected):
    assert tax_treatment(_account(name, kind), subtype) == expected


def test_the_accounts_list_says_how_each_account_is_taxed(db, owner, plaid_keys):  # noqa: F811
    plaid = FakePlaid(accounts=[
        {"account_id": "p-brk", "name": "Brokerage Account", "mask": "4321",
         "type": "investment", "subtype": "brokerage", "balances": {"current": 1600.0}},
        {"account_id": "p-529", "name": "Education Account", "mask": "5290",
         "type": "investment", "subtype": "529", "balances": {"current": 900.0}},
        {"account_id": "p-card", "name": "Rewards Card", "mask": "2222",
         "type": "credit", "subtype": "credit card", "balances": {"current": 300.0}},
    ], holdings=[])
    service = PlaidLinkService(db, plaid)
    found = service.finish(owner.id, "public-token")
    service.confirm(owner.id, found["connection_id"], [
        {"link_id": a["link_id"], "action": "new"} for a in found["accounts"]
    ])
    # The 529 was given the kind "taxable" by hand: its subtype still says how it is taxed.
    college = db.query(Account).join(BrokerageAccount, BrokerageAccount.account_id == Account.id).filter(
        BrokerageAccount.plaid_subtype == "529").one()
    college.kind = "taxable"
    db.commit()

    shown = {a["number_last4"]: a["tax_treatment"] for a in PortalService(db, owner.id).accounts()}
    assert shown == {"4321": TAXABLE, "5290": TAX_FREE, "2222": None}
