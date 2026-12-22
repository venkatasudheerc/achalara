"""How an account is taxed: on what it earns each year, only when money leaves
it, or not at all.

An account's kind says what it is for (retirement, kids) and does not settle
this: a 529 and a custodial (UTMA) account are both "kids", but a UTMA's gains
and dividends are taxed each year (to the minor) and a 529's are not. Plaid's
subtype is the institution's own word for the account, so it decides where it
names a kind of account with a tax rule of its own; otherwise the kind and the
account's name do. A card or loan is not taxed: None.
"""
import re
from typing import Optional

from app.services.account_kind import KIDS, OWED, RETIREMENT, kind_of

TAXABLE = "taxable"  # what it earns is taxed in the year it is earned
DEFERRED = "deferred"  # taxed only when money is taken out
TAX_FREE = "tax_free"  # not taxed when earned, nor when taken out for its purpose
TREATMENTS = (TAXABLE, DEFERRED, TAX_FREE)

# Plaid subtypes that name a tax rule. "brokerage" is left out on purpose: it
# says only that the account holds investments, so the kind decides.
_BY_SUBTYPE = {
    **{s: TAX_FREE for s in ("roth", "roth 401k", "529", "education savings account", "hsa")},
    **{s: DEFERRED for s in (
        "401a", "401k", "403b", "457b", "ira", "sep ira", "simple ira", "keogh", "pension",
        "rollover ira", "sarsep", "thrift savings plan", "profit sharing plan",
    )},
    **{s: TAXABLE for s in ("utma", "ugma")},
}
_ROTH = re.compile(r"\broth\b")
_EDUCATION = re.compile(r"\b(529|coverdell|esa)\b")


def tax_treatment(account, plaid_subtype: Optional[str] = None) -> Optional[str]:
    """``TAXABLE``, ``DEFERRED`` or ``TAX_FREE`` for ``account``; None for one
    that owes (a card or loan)."""
    named = _BY_SUBTYPE.get((plaid_subtype or "").strip().lower())
    if named is not None:
        return named
    kind = kind_of(account)
    if kind in OWED:
        return None
    name = (account.name or "").lower()
    if kind == RETIREMENT:
        return TAX_FREE if _ROTH.search(name) else DEFERRED
    if kind == KIDS:
        return TAX_FREE if _EDUCATION.search(name) else TAXABLE
    return TAXABLE  # an ordinary investment account, cash, checking, savings
