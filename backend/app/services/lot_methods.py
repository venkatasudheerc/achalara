"""Which lots a sale closed, sale by sale, as the brokerage ran it.

A brokerage fixes a sale's lot method (FIFO or MinTax) when the sale is made and
never changes it after settlement. Each sale keeps its own (``Trade.lot_method``):
a new sale takes its account's method when it is stored, so changing the account's
method later moves only sales made after. A sale the brokerage ran another way
(an account default changed on a day, a security set apart) is corrected here,
from what the brokerage's realised lot details say.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.account import Account
from app.models.sleeve import Sleeve
from app.models.trade import Trade
from app.services.tax_lots import LOT_METHODS


@dataclass
class Change:
    trade_id: str
    sleeve_id: str
    day: date
    symbol: str
    quantity: float
    was: Optional[str]


def plan(
    db: Session,
    account: Account,
    method: str,
    symbol: Optional[str] = None,
    since: Optional[date] = None,
    until: Optional[date] = None,
) -> List[Change]:
    """The account's sales, of one symbol or all, between two days (either may be
    open), whose method is not ``method`` now."""
    if method not in LOT_METHODS:
        raise ValueError(f"method must be one of {', '.join(LOT_METHODS)}")
    query = (
        db.query(Trade)
        .join(Sleeve, Sleeve.id == Trade.sleeve_id)
        .filter(Sleeve.account_id == account.id, Trade.action == "SELL")
    )
    if symbol:
        query = query.filter(Trade.symbol == symbol)
    if since:
        query = query.filter(Trade.trade_date >= since)
    if until:
        query = query.filter(Trade.trade_date <= until)
    return [
        Change(t.id, t.sleeve_id, t.trade_date, t.symbol, float(t.quantity), t.lot_method)
        for t in query.order_by(Trade.trade_date, Trade.id)
        if (t.lot_method or account.cost_basis_method) != method
    ]


def apply(db: Session, changes: List[Change], method: str) -> None:
    """Set each sale's method and rebuild what read it."""
    if not changes:
        return
    for change in changes:
        db.get(Trade, change.trade_id).lot_method = method
    db.flush()
    from app.services.performance_build_service import rebuild_for_sleeves

    rebuild_for_sleeves(db, {c.sleeve_id for c in changes})
    db.commit()
