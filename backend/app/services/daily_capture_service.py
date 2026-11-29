"""Recording what the institution reports for a day.

A feed that fetched an account's figures (the Plaid refresh, a first pull)
stores the holdings, cash and account total through ``record``. Those are the day's facts: nothing has to
be inferred from trades, price history or the timing of a transaction feed.
What is captured is never rewritten; what cannot be captured on the day (a day
the job did not run) can only be reconstructed afterwards, less surely.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.connectors.models import is_option_symbol
from app.models.perf import DailyHolding, DailyPrice, DailyValuation
from app.models.sleeve import Sleeve
from app.models.trade import Trade
from app.services.connection_service import ConnectionService
from app.services.sleeve_routing import sleeve_for_type
from app.services.performance_build_service import (
    CENT,
    ZERO,
    PerformanceBuildService,
)

logger = logging.getLogger(__name__)


class DailyCaptureService:
    """Captures the brokerage's figures for the day into the perf schema."""

    def __init__(self, db: Session, connections: Optional[ConnectionService] = None):
        self.db = db
        self.connections = connections or ConnectionService(db)

    def record(
        self,
        ba,
        day: date,
        holdings,
        cash: Optional[Decimal],
        reported_total,
        valuation_adjustment: Optional[Decimal] = None,
    ) -> Dict:
        """Store one day as the institution reported it: its holdings (each with
        the price it came with), its cash and its total. A feed that fetched the
        figures itself (Plaid) records them through here. ``valuation_adjustment``
        is passed to the reconciliation where the feed cannot work it out."""
        if ba.status != "mapped" or not ba.default_sleeve_id or not ba.account_id:
            raise ValueError("Map the account to a sleeve before capturing it")
        now = datetime.now(timezone.utc)
        sleeve_ids = [
            row[0]
            for row in self.db.query(Sleeve.id).filter(
                Sleeve.account_id == ba.account_id
            )
        ]
        placed = self._placements(sleeve_ids)

        # --- holdings, and the prices they came with ---------------------
        self.db.query(DailyHolding).filter(
            DailyHolding.account_id == ba.account_id, DailyHolding.as_of_date == day
        ).delete(synchronize_session=False)
        by_sleeve: Dict[str, Decimal] = {sid: ZERO for sid in sleeve_ids}
        merged: Dict[str, dict] = {}
        for holding in holdings:
            price = holding.market_price
            value = holding.quantity * price if price is not None else ZERO
            entry = merged.setdefault(
                holding.symbol,
                {
                    "quantity": ZERO,
                    "value": ZERO,
                    "price": price,
                    "type": holding.security_type,
                    "cost": ZERO,
                    "costed": True,
                },
            )
            entry["quantity"] += holding.quantity
            entry["value"] += value
            # The connector reports a missing cost as zero. One uncosted lot
            # leaves the whole holding without a cost, not with a wrong one.
            if holding.avg_cost:
                entry["cost"] += holding.quantity * holding.avg_cost
            else:
                entry["costed"] = False
        holdings_value = ZERO
        for symbol, entry in merged.items():
            sleeve_id = placed.get(symbol) or sleeve_for_type(ba, entry["type"])
            value = entry["value"].quantize(CENT)
            self.db.add(
                DailyHolding(
                    account_id=ba.account_id,
                    sleeve_id=sleeve_id,
                    as_of_date=day,
                    symbol=symbol,
                    security_type=entry["type"],
                    quantity=entry["quantity"],
                    price=entry["price"],
                    market_value=value,
                    avg_cost=(
                        entry["cost"] / entry["quantity"]
                        if entry["costed"] and entry["quantity"]
                        else None
                    ),
                    captured_at=now,
                )
            )
            by_sleeve[sleeve_id] = by_sleeve.get(sleeve_id, ZERO) + value
            holdings_value += value
            # A contract's price is kept with its holding only: the price table
            # holds what securities closed at, which the rebuild values with.
            if entry["price"] is not None and not is_option_symbol(symbol):
                self._store_price(symbol, day, entry["price"], now)

        # --- the account, as the brokerage totals it ----------------------
        if reported_total is None:
            reported_total = holdings_value + (cash or ZERO)
        reported_total = Decimal(str(reported_total)).quantize(CENT)
        securities = reported_total - (cash or ZERO)

        # What the total holds beyond the listed holdings and the cash is
        # options a holdings feed left out (a file, or a day recorded before
        # contracts were listed), at the brokerage's own value.
        beyond = securities - holdings_value
        unpriced: Dict[str, Decimal] = {sid: ZERO for sid in by_sleeve}
        if beyond != 0:
            options_sleeve = sleeve_for_type(ba, "OPTION")
            by_sleeve[options_sleeve] = by_sleeve.get(options_sleeve, ZERO) + beyond
            unpriced[options_sleeve] = unpriced.get(options_sleeve, ZERO) + abs(beyond)

        self._store_valuation(
            {"account_id": ba.account_id},
            day,
            securities,
            cash,
            reported_total,
            abs(beyond),
            now,
        )
        for sleeve_id in sleeve_ids:
            value = by_sleeve.get(sleeve_id, ZERO)
            self._store_valuation(
                {"sleeve_id": sleeve_id},
                day,
                value,
                None,
                value,
                unpriced.get(sleeve_id, ZERO),
                now,
            )
        self.db.commit()

        # Brokerage figures are in hand, so refresh the comparison with our
        # trades from the same read, then work the day's flows and return in.
        try:
            self.connections.reconcile(
                ba.id, holdings=holdings, valuation_adjustment=valuation_adjustment
            )
        except Exception as exc:  # noqa: BLE001
            self.db.rollback()
            logger.warning("Reconciliation failed for account %s: %s", ba.id, exc)
        PerformanceBuildService(self.db).rebuild_account(ba.account_id)

        return {
            "as_of_date": day,
            "holdings": len(merged),
            "holdings_value": float(holdings_value),
            "cash_value": float(cash) if cash is not None else None,
            "total_value": float(reported_total),
        }

    # ------------------------------------------------------------------

    def _placements(self, sleeve_ids: List[str]) -> Dict[str, str]:
        """The sleeve of this account that already holds each symbol."""
        placed: Dict[str, str] = {}
        for symbol, sleeve_id in (
            self.db.query(Trade.symbol, Trade.sleeve_id)
            .filter(Trade.sleeve_id.in_(sleeve_ids))
            .distinct()
        ):
            placed.setdefault(symbol, sleeve_id)
        return placed

    def _store_price(
        self, symbol: str, day: date, price: Decimal, now: datetime
    ) -> None:
        row = (
            self.db.query(DailyPrice)
            .filter(
                DailyPrice.symbol == symbol,
                DailyPrice.price_date == day,
                DailyPrice.source == "brokerage",
            )
            .first()
        )
        if row is None:
            row = DailyPrice(symbol=symbol, price_date=day, source="brokerage")
            self.db.add(row)
        row.close = price
        row.fetched_at = now

    def _store_valuation(
        self, owner: dict, day: date, securities, cash, total, unpriced, now
    ) -> None:
        query = self.db.query(DailyValuation).filter(DailyValuation.as_of_date == day)
        if "account_id" in owner:
            query = query.filter(DailyValuation.account_id == owner["account_id"])
        else:
            query = query.filter(DailyValuation.sleeve_id == owner["sleeve_id"])
        row = query.first()
        if row is None:
            row = DailyValuation(as_of_date=day, **owner)
            self.db.add(row)
        row.securities_value = Decimal(str(securities)).quantize(CENT)
        row.cash_value = cash.quantize(CENT) if cash is not None else None
        row.total_value = Decimal(str(total)).quantize(CENT)
        row.unpriced_value = Decimal(str(unpriced)).quantize(CENT)
        row.basis = "observed"
        row.computed_at = now
        # Flows and the day's return are worked in by the rebuild that follows.
        row.flow_in = row.flow_in or ZERO
        row.flow_out = row.flow_out or ZERO
        row.advisory_fees = row.advisory_fees or ZERO
