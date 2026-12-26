"""The order of one symbol's trades on one day, as the brokerage's lot details show it.

No feed or file gives a time of day: Plaid stamps every trade at midnight and the
custodian's activity file lists a day's rows in no fixed order. Lot matching reads
a day's trades buys before sells and otherwise in the order they were stored
(``corporate_actions.day_order``). When two purchases of one day cost differently,
that order decides which a sale closes and which one a wash sale's loss goes into,
so the brokerage's 1099 can differ by the difference. A person corrects it here,
from the realised lot details, and the order is kept on the trades
(``Trade.day_position``). It is never worked out.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.account import Account
from app.models.sleeve import Sleeve
from app.models.trade import Trade

SIDES = ("BUY", "SELL")


def trades_on(db: Session, account: Account, symbol: str, day: date, side: str) -> List[Trade]:
    """The account's trades of ``symbol`` on ``day`` on one side, in the order lot
    matching reads them now."""
    if side not in SIDES:
        raise ValueError(f"side must be one of {', '.join(SIDES)}")
    stored = (
        db.query(Trade)
        .join(Sleeve, Sleeve.id == Trade.sleeve_id)
        .filter(
            Sleeve.account_id == account.id,
            Trade.symbol == symbol,
            Trade.trade_date == day,
            Trade.action == side,
        )
        .order_by(Trade.id)
        .all()
    )
    return sorted(stored, key=lambda t: t.day_position or 0)  # stable, as the matching is


def set_order(db: Session, account: Account, trades: List[Trade], order: Optional[List[int]]) -> None:
    """Put ``trades`` (as ``trades_on`` gave them) in ``order``, their numbers from
    1 in that list, first to last; ``None`` forgets a by-hand order. Rebuilds what
    read them."""
    if order is not None and sorted(order) != list(range(1, len(trades) + 1)):
        raise ValueError(f"give each of the numbers 1 to {len(trades)} once")
    now = datetime.now(timezone.utc)
    if order is None:
        for trade in trades:
            trade.day_position = None
            trade.day_position_set_at = now
    else:
        for position, number in enumerate(order, 1):
            trade = trades[number - 1]
            trade.day_position = position
            trade.day_position_set_at = now
    db.flush()
    from app.services.performance_build_service import rebuild_for_sleeves

    rebuild_for_sleeves(db, {t.sleeve_id for t in trades})
    db.commit()
