"""How far an account's record can be trusted: complete, provisional or incomplete.

Three checks, each comparing what our transactions add up to with the
institution's own record:

- **The opening** (``opening_position``): the history before the first
  transaction works back to fewer than no shares, or to cash below nothing in an
  account not owed money. A transaction is missing before the history starts.
- **Holdings** (``AccountImportService.holdings_check``): each day the
  institution recorded holdings against what the trades add up to.
- **Cash** (``cash_check``): each day the institution recorded cash against the
  balance the transactions on file work back to. The record is worked back from
  today, so the latest day always agrees; an earlier day that differs means a
  movement between it and the next day that agrees is missing, and every day
  before it is out by that amount. A day that left options unlisted is not
  compared (see ``cash_check``). In any account, a few days that differ and
  then agree again are the balance and the transactions' dates out of step,
  not a gap (``_past_timing``). A day whose figure is its close less exactly
  that day's dividends and interest agrees too (``_income_by_day``): the income
  is dated the day and shows in the institution's cash the next.

A difference in the last ``SETTLE_DAYS`` days may still clear as transactions
post, so it makes the account provisional, not incomplete. Nothing here changes
a figure; screens say how sure a figure is, and nudges are never built on an
account that is not complete.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount
from app.models.cash_activity import CashActivity
from app.models.perf import DailyValuation
from app.models.sleeve import Sleeve
from app.services.cash_ledger import CashLedger

COMPLETE = "complete"
PROVISIONAL = "provisional"
INCOMPLETE = "incomplete"
# Calendar days a difference may take to clear while transactions post.
SETTLE_DAYS = 5
_CENT = Decimal("0.01")
# How the opening records that it was held back by a cash difference
# (``OpeningPositionService.refresh``): the cash check's own finding, not a
# separate fault, so it is said once, with the cash.
CASH_HELD_BACK = "cash differs from the institution's record on "


def _opening_problems(links: List[BrokerageAccount]) -> Tuple[List[str], bool]:
    """What the start of the history could not be worked back from, apart from
    the cash difference, and whether a cash difference held it back."""
    stored = [p for link in links for p in (link.reconciliation or {}).get("opening_problems") or []]
    own = [p for p in stored if not p.startswith(CASH_HELD_BACK)]
    return own, len(own) < len(stored)


# An institution's cash can show a movement a day or a weekend apart from the
# date its transaction carries (money received on a Saturday is dated Monday; a
# settlement fund's month-end dividend is dated the last day and shows the next),
# so a few days in a row can differ and then agree again. Days apart, at most.
TIMING_DAYS = 4


def _past_timing(recorded: List[Tuple[date, Decimal]], differing: List[date]) -> List[date]:
    """The differing days of an account's cash, less those that are only timing.

    The record is worked back from today, so a movement missing from the history
    makes every recorded day before it differ, back to the first. A run of
    differing days with an agreeing day on each side is the opposite: the
    movements between those two days are all on file and add up, only dated a
    little apart from when the balance showed them. Such a run, spanning no more
    than ``TIMING_DAYS``, is not a gap, in any kind of account: the check only
    says how far the record can be trusted and changes no figure."""
    wrong = set(differing)
    days = [day for day, _ in recorded]
    kept: List[date] = []
    run: List[date] = []
    for day in days + [None]:
        if day is not None and day in wrong:
            run.append(day)
            continue
        if run:
            start = days.index(run[0])
            bounded = start > 0 and day is not None
            if not (bounded and (run[-1] - run[0]).days <= TIMING_DAYS):
                kept += run
            run = []
    return kept


# Income an institution dates one day and puts in its cash the next: a settlement
# fund's month-end dividend, reinvested into the fund itself, is the case seen.
_LATE_INCOME = ("DIVIDEND", "INTEREST")


def _income_by_day(db: Session, account: Account) -> Dict[date, Decimal]:
    """The account's dividends and interest on file, added up by the day they carry."""
    rows = (
        db.query(CashActivity.activity_date, func.sum(CashActivity.amount))
        .join(Sleeve, Sleeve.id == CashActivity.sleeve_id)
        .filter(Sleeve.account_id == account.id, CashActivity.type.in_(_LATE_INCOME))
        .group_by(CashActivity.activity_date)
    )
    return {day: Decimal(str(total)) for day, total in rows if total}


def cash_check(db: Session, account: Account, today: Optional[date] = None) -> Optional[Dict]:
    """Each day the institution recorded the account's cash, against the balance
    the transactions on file work back to. None when there is nothing to compare.

    A day's figure may be taken before that day's movements show, so a day
    agrees when it matches the balance at its close or at the close before, or
    its close less exactly the dividends and interest dated that day (income the
    institution dates one day and adds to its cash the next). This holds on any
    day, the first one compared included, where ``_past_timing`` cannot help:
    it needs an agreeing day before the difference.

    A day that left part of its total unlisted (``unpriced_value``: options,
    before contracts were listed one by one) is not compared: its cash was read
    as the settlement fund alone, while a margin account also keeps cash beside
    it (credits and debits), which the transactions move too.
    """
    today = today or date.today()
    ledger = CashLedger.for_accounts(db, [account.id])
    if ledger is None:
        return None
    recorded = [
        (row.as_of_date, Decimal(str(row.cash_value)))
        for row in db.query(DailyValuation)
        .filter(
            DailyValuation.account_id == account.id,
            DailyValuation.sleeve_id.is_(None),
            DailyValuation.basis == "observed",
            DailyValuation.cash_value.isnot(None),
            func.abs(func.coalesce(DailyValuation.unpriced_value, 0)) < 1,
        )
        .order_by(DailyValuation.as_of_date)
    ]
    if not recorded:
        return None
    differing: List[date] = []
    figures: Dict[date, Tuple[Decimal, Decimal]] = {}
    income = _income_by_day(db, account)
    for day, cash in recorded:
        at_close = ledger.balance_on(day) - ledger.pending
        before = ledger.balance_on(day - timedelta(days=1)) - ledger.pending
        readings = [at_close, before]
        if day in income:
            readings.append(at_close - income[day])
        if min(abs(cash - ours) for ours in readings) > _CENT:
            differing.append(day)
            # The nearer of the two readings is the one the difference is stated against.
            figures[day] = (cash, min(at_close, before, key=lambda ours: abs(cash - ours)))
    if differing:
        differing = _past_timing(recorded, differing)
    if not differing:
        return {"state": COMPLETE, "last_differed": None, "agrees_from": None}
    last = max(differing)
    agrees_from = next((day for day, _ in recorded if day > last), None)
    return {
        "state": PROVISIONAL if last >= today - timedelta(days=SETTLE_DAYS) else INCOMPLETE,
        "last_differed": last,
        "agrees_from": agrees_from,
        "custodian_cash": figures[last][0],
        "our_cash": figures[last][1],
    }


def account_health(db: Session, account: Account, today: Optional[date] = None) -> Dict:
    """The account's state, the reasons for it in plain words, and where a
    download should start to repair it (``download_from``)."""
    from app.services.account_import_service import AccountImportService

    today = today or date.today()
    states: List[str] = []
    reasons: List[str] = []
    starts: List[date] = []

    links = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).all()
    problems, held_back = _opening_problems(links)
    notes = [n for link in links for n in (link.reconciliation or {}).get("opening_notes") or []]
    if problems:
        states.append(INCOMPLETE)
        reasons.append("A transaction is missing from the start of the history: it does not add up to what is held.")
    elif notes:
        states.append(PROVISIONAL)
        reasons.append("The start of the history is out by a few cents, read as rounding.")

    # A holding of shares and cash is never worth less than nothing; a rebuilt day
    # below it means the history is missing a transaction (a sale of shares it
    # never saw bought), whatever the other checks say.
    from app.services.account_kind import OWED, kind_of

    if kind_of(account) not in OWED:
        lowest = (
            db.query(DailyValuation.as_of_date)
            .filter(
                DailyValuation.account_id == account.id,
                DailyValuation.sleeve_id.is_(None),
                DailyValuation.total_value < -_CENT,
            )
            .order_by(DailyValuation.as_of_date.desc())
            .first()
        )
        if lowest is not None:
            states.append(INCOMPLETE)
            reasons.append(
                f"Its rebuilt history is worth less than nothing on {lowest[0]:%-d %b %Y}, "
                "which shares and cash cannot be: a transaction before it is missing."
            )

    holdings = AccountImportService(db).holdings_check(account)
    if holdings and holdings["differences"]:
        since = holdings["first_differed"]
        # Recent only if they agreed before: a difference since the very first
        # record is history missing, not trades still arriving.
        recent = (
            since is not None
            and holdings.get("last_agreed") is not None
            and since >= today - timedelta(days=SETTLE_DAYS)
        )
        states.append(PROVISIONAL if recent else INCOMPLETE)
        reasons.append(
            "Recent trades are still arriving." if recent
            else f"Holdings differ from the institution's record since {since:%-d %b %Y}."
        )
        if not recent and holdings.get("download_from"):
            starts.append(holdings["download_from"])

    cash = cash_check(db, account, today)
    if cash and cash["state"] != COMPLETE:
        states.append(cash["state"])
        if cash["state"] == PROVISIONAL:
            reasons.append("Recent transactions are still posting.")
        else:
            reasons.append(
                f"Cash differs from the institution's record on {cash['last_differed']:%-d %b %Y}: "
                "a movement after it is missing."
            )
            starts.append(cash["last_differed"])
    if held_back and not problems:
        # Worked back from today, the opening is only as good as the history after
        # it, so it waits for the cash to agree (until the next rebuild, after).
        states.append(INCOMPLETE)
        reasons.append("The start of the history is worked out once the cash agrees.")

    state = INCOMPLETE if INCOMPLETE in states else PROVISIONAL if PROVISIONAL in states else COMPLETE
    return {
        "state": state,
        "reasons": reasons,
        "download_from": min(starts) if starts else None,
    }


def gap_details(db: Session, account: Account, today: Optional[date] = None) -> Dict:
    """What is behind an account's health, for a person who asks: the holdings
    that differ, the cash that differs, and what the start of the history could
    not be worked back from. Read only; the same checks as ``account_health``."""
    from app.services.account_import_service import AccountImportService

    links = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).all()
    # The cash difference that held the opening back is given once, as ``cash``.
    opening, _ = _opening_problems(links)
    holdings = AccountImportService(db).holdings_check(account)
    cash = cash_check(db, account, today)
    cash_gap = None
    if cash and cash["state"] != COMPLETE:
        cash_gap = {
            "last_differed": cash["last_differed"],
            "custodian_cash": float(cash["custodian_cash"]),
            "our_cash": float(cash["our_cash"]),
            "difference": float(cash["custodian_cash"] - cash["our_cash"]),
        }
    return {
        "account_id": account.id,
        "holdings_as_of": holdings["as_of"] if holdings else None,
        "holdings": holdings["differences"] if holdings else [],
        "first_differed": holdings["first_differed"] if holdings else None,
        "last_agreed": holdings["last_agreed"] if holdings else None,
        "cash": cash_gap,
        "opening": opening,
    }
