"""Cash a plan's recorded days hold that the plan never held.

Plaid can send a workplace or college plan's balance a day newer than its
holdings. Read before ``plaid_reader.is_plan``, the difference (a contribution
and a day's price move) was stored as the day's cash, so the plan's cash check
found money no transaction explains. ``repair`` shows each such day and, with
``apply``, sets its cash to nothing and its total to its holdings, sets the
cash the ledger works back from to nothing, and rebuilds the account. The
holdings stay as recorded. Only plans are looked at; safe to repeat.

A plan's day recorded afterwards has cash only where Plaid lists a cash holding,
so this is for days recorded before; a plan holding cash on such a day is not
told apart from one that did not (none has been seen).
"""
from __future__ import annotations

from decimal import Decimal
from typing import Dict, List

from sqlalchemy.orm import Session

from app.connectors import plaid_reader
from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount
from app.models.perf import DailyValuation
from app.models.sleeve import Sleeve

ZERO = Decimal(0)


def repair(db: Session, apply: bool = False) -> Dict:
    """Each plan's recorded days with cash: how many, and the cash on its latest
    one. Changes nothing unless ``apply``."""
    from app.services.performance_build_service import rebuild_for_sleeves

    shown: List[Dict] = []
    touched: List[List[str]] = []
    links = [
        link
        for link in db.query(BrokerageAccount).filter(BrokerageAccount.account_id.isnot(None))
        if plaid_reader.is_plan(link.plaid_subtype)
    ]
    for link in links:
        days = (
            db.query(DailyValuation)
            .filter(
                DailyValuation.account_id == link.account_id,
                DailyValuation.basis == "observed",
                DailyValuation.cash_value.isnot(None),
                DailyValuation.cash_value != 0,
            )
            .order_by(DailyValuation.as_of_date)
            .all()
        )
        if not days:
            continue
        account = db.get(Account, link.account_id)
        shown.append(
            {
                "account": f"{account.name} ..{account.last_four or link.number_last4 or ''}".strip(),
                "days": len(days),
                "first": days[0].as_of_date,
                "last": days[-1].as_of_date,
                "last_cash": days[-1].cash_value,
            }
        )
        if not apply:
            continue
        for day in days:
            day.cash_value = ZERO
            day.total_value = day.securities_value
        link.cash_balance = ZERO
        touched.append([s[0] for s in db.query(Sleeve.id).filter(Sleeve.account_id == link.account_id)])
    if apply and touched:
        db.commit()
        for sleeve_ids in touched:
            if sleeve_ids:
                rebuild_for_sleeves(db, sleeve_ids)
    return {"accounts": shown, "rebuilt": len(touched) if apply else 0}
