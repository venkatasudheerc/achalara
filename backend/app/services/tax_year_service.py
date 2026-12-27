"""The Tax page's "This year so far": what the accounts on the viewer's return
have recorded for a tax year, as the custodians will report it.

Facts only. Sales are read the brokerage's way (``tax_lots``: wash sales, the
60/40 split of index options, written options as short-term), as the 1099-B
will show them; income by what the source said each row is for tax
(``cash_activities.tax_kind``). Nothing here estimates tax owed, nets gains
against losses across accounts, applies a limit, or advises.

Which accounts: exactly ``TaxReturnService.readable`` (the viewer's own taxable
accounts, or every account on a confirmed joint return, which each member reads
for tax whether or not it is shared with them); those on the return the viewer
may not read (an advisor's preview of what is not shared with the advisor) are
a count, never figures. An
account whose record is incomplete is listed and left out of the totals: a
missing transaction could be a sale or a dividend.
"""
from collections import Counter
from datetime import date
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.models.account import Account
from app.models.client import Client
from app.models.cash_activity import MARGIN_INTEREST, CashActivity
from app.services.account_health import INCOMPLETE, PROVISIONAL, account_health
from app.services.auth_service import display_name, last_four
from app.services.portal_service import PortalService
from app.services.tax_lots import UNMARKED
from app.services.tax_return_service import TaxReturnService, first_name

# What each tax kind is on the year's page, by field. Return of capital is
# not income (it lowers the shares' cost) and is kept apart.
_FIELD = {
    "qualified": "qualified_dividends",
    "ordinary": "ordinary_dividends",
    "dividend_unsplit": "dividends_unsplit",
    "cap_gain_lt": "capital_gain_distributions",
    "cap_gain_st": "capital_gain_distributions",
    "in_lieu": "other_income",
    "other_income": "other_income",
    "interest": "interest",
    "return_of_capital": "return_of_capital",
    "foreign_tax": "tax_withheld",
    "margin_interest": "margin_interest",
}
# A row stored before its tax kind was kept: read by its type alone.
_BY_TYPE = {
    "DIVIDEND": "dividend_unsplit",
    "INTEREST": "interest",
    MARGIN_INTEREST: "margin_interest",
    "WITHHOLDING": "foreign_tax",
}
FIELDS = (
    "qualified_dividends", "ordinary_dividends", "dividends_unsplit",
    "capital_gain_distributions", "interest", "other_income",
    "return_of_capital", "tax_withheld", "margin_interest",
)


def _sales() -> Dict:
    return {
        "count": 0, "short_term": 0.0, "long_term": 0.0, "disallowed_loss": 0.0,
        "proceeds": 0.0, "cost": 0.0, "unmarked": 0,
    }


def _income() -> Dict:
    return {**{f: 0.0 for f in FIELDS}, "kind_not_recorded": 0}


def _add(total: Dict, part: Dict) -> None:
    for field, value in part.items():
        total[field] += value


class TaxYearService:
    def __init__(self, db: Session, client_id: str, advisor_user_id: Optional[str] = None):
        self.db = db
        self.client_id = client_id
        self.advisor_user_id = advisor_user_id

    def so_far(self, year: int, today: Optional[date] = None) -> Dict:
        today = today or date.today()
        start, end = date(year, 1, 1), date(year, 12, 31)
        returns = TaxReturnService(self.db, self.client_id, self.advisor_user_id)
        readable = returns.readable(year)
        hidden = returns.accounts_on_return(year)[1]
        sales, income = _sales(), _income()
        accounts: List[Dict] = []
        if readable:
            portal = PortalService(self.db, self.client_id, self.advisor_user_id)
            # The return's accounts, as the tax rule decides them: on a joint
            # return a spouse's own account is read here even when the portal
            # would not show it, and only here (TaxReturnService._on_return).
            portal.visible = readable
            for account, theirs in readable:
                row = self._account(portal, account, theirs, start, end, today)
                if row["counted"]:
                    _add(sales, row["sales"])
                    _add(income, row["income"])
                accounts.append(row)
        return {
            "tax_year": year,
            # The year is still running: the figures are as of today.
            "through": min(today, end),
            "year_over": today > end,
            "sales": sales,
            "income": income,
            "accounts": accounts,
            "left_out": sum(1 for a in accounts if not a["counted"]),
            "hidden": hidden,
        }

    def _account(
        self, portal: PortalService, account: Account, theirs: bool, start: date, end: date, today: date
    ) -> Dict:
        account_id = account.id
        owner = self.db.get(Client, account.client_id) if theirs else None
        health = account_health(self.db, account, today)
        realized = portal.realized(start=start, end=end, account_id=account_id)
        sales = _sales()
        sales.update(
            count=realized["count"],
            short_term=realized["short_term"],
            long_term=realized["long_term"],
            disallowed_loss=realized["disallowed_loss"],
            proceeds=realized["proceeds"],
            cost=realized["cost"],
            unmarked=sum(1 for lot in realized["positions"] if UNMARKED in (lot.get("adjustments") or [])),
        )
        return {
            "account_id": account_id,
            # Named here, never by number: a spouse's account may not be in the
            # viewer's own list of accounts to look the name up in.
            "account_name": account.display_name or display_name(account),
            "last_four": last_four(account),
            "owner": first_name(owner.name) if owner else None,
            "state": health["state"],
            # An incomplete record could be missing a sale or a dividend: it is not added in.
            "counted": health["state"] != INCOMPLETE,
            "provisional": health["state"] == PROVISIONAL,
            "download_from": health.get("download_from"),
            "sales": sales,
            "income": self._income(portal, account_id, start, end),
        }

    def _income(self, portal: PortalService, account_id: str, start: date, end: date) -> Dict:
        sleeves = [r.sleeve.id for r in portal._refs(account_id)] or [""]
        figures = _income()
        unsorted: Counter = Counter()
        rows = self.db.query(CashActivity.type, CashActivity.tax_kind, CashActivity.amount).filter(
            CashActivity.sleeve_id.in_(sleeves),
            CashActivity.activity_date >= start,
            CashActivity.activity_date <= end,
        )
        for cash_type, tax_kind, amount in rows:
            kind = tax_kind or _BY_TYPE.get(cash_type)
            if kind is None:
                continue  # money in or out, a fee: not on a tax form here
            if tax_kind is None and cash_type == "DIVIDEND":
                unsorted["dividend"] += 1
            field = _FIELD.get(kind)
            if field:
                figures[field] += float(amount)
        figures["kind_not_recorded"] = unsorted["dividend"]
        return figures
