"""Cash activity service — dividends, fees and other non-trade money movements.

Performance here is securities-only: a sleeve's value is its open positions,
BUYs are money put in and SELLs are money taken out. There is no cash balance.
Income fits that model as money taken out without selling anything; deposits
and withdrawals do not belong in it at all, so they are stored but never
counted as returns.
"""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.connectors.models import REPORT_ID_PREFIX, NormalizedCashActivity
from app.models.cash_activity import INCOME_TYPES, MARGIN_INTEREST, CashActivity
from app.models.trade import Trade

logger = logging.getLogger(__name__)


class CashActivityService:
    """Persists cash activities and exposes the ones that count as returns."""

    def __init__(self, db: Session):
        self.db = db

    def ingest(
        self,
        activities: List[NormalizedCashActivity],
        sleeve_id: str,
        dedup_sleeve_ids: Optional[List[str]] = None,
    ) -> Dict:
        """Persist new cash activities into a sleeve, skipping known ones.

        ``dedup_sleeve_ids`` widens the duplicate check beyond the target
        sleeve, as in ``IngestionService.ingest_to_sleeve``. Does not commit;
        the caller owns the transaction.
        """
        scope = dedup_sleeve_ids or [sleeve_id]
        existing = set()
        stored_type: Dict[str, Tuple[str, str, Optional[str]]] = {}
        # Rows a custodian's report added share no id with the feed: the same
        # amount on the same day is the same movement.
        from_report = set()
        for row_id, external_id, day, amount, kind, tax_kind in self.db.query(
            CashActivity.id,
            CashActivity.external_id,
            CashActivity.activity_date,
            CashActivity.amount,
            CashActivity.type,
            CashActivity.tax_kind,
        ).filter(CashActivity.sleeve_id.in_(scope)):
            existing.add(external_id)
            stored_type[external_id] = (row_id, kind, tax_kind)
            if external_id.startswith(REPORT_ID_PREFIX):
                from_report.add((day, Decimal(str(amount))))
        imported = 0
        earliest: Optional[date] = None
        twins: List[str] = []
        retyped = 0
        for activity in activities:
            if activity.external_id in existing:
                # A row on file read again: the source's new reading of what it
                # is (a fee that is margin interest, a dividend that is
                # qualified) replaces the old one. Only the type and the tax
                # kind: the amount and the day stay as stored.
                row_id, kind, tax_kind = stored_type.get(
                    activity.external_id, (None, activity.type, activity.tax_kind)
                )
                if row_id is not None and (kind, tax_kind) != (activity.type, activity.tax_kind):
                    row = self.db.get(CashActivity, row_id)
                    row.type, row.tax_kind = activity.type, activity.tax_kind
                    stored_type[activity.external_id] = (row_id, activity.type, activity.tax_kind)
                    retyped += 1
                continue
            day = activity.occurred_at.date()
            amount = Decimal(str(activity.amount)).quantize(Decimal("0.01"))
            if not activity.external_id.startswith(REPORT_ID_PREFIX):
                # The same amount within three days is the movement a
                # custodian's report already added: its row counts the cash.
                twin = next(
                    (k for k in sorted(from_report, key=lambda k: abs((k[0] - day).days))
                     if k[1] == amount and abs((k[0] - day).days) <= 3),
                    None,
                )
                if twin is not None:
                    from_report.discard(twin)
                    twins.append(activity.external_id)
                    continue
            existing.add(activity.external_id)
            activity_date = activity.occurred_at.date()
            self.db.add(
                CashActivity(
                    sleeve_id=sleeve_id,
                    activity_date=activity_date,
                    type=activity.type,
                    symbol=activity.symbol,
                    amount=activity.amount,
                    notes=activity.notes,
                    tax_kind=activity.tax_kind,
                    external_id=activity.external_id,
                )
            )
            imported += 1
            if earliest is None or activity_date < earliest:
                earliest = activity_date
        self.db.flush()
        return {
            "imported": imported,
            "duplicates": len(activities) - imported,
            "retyped": retyped,
            "earliest_activity_date": earliest,
            "report_twins": twins,
        }

    def list_for_sleeves(self, sleeve_ids: List[str]) -> List[Dict]:
        """Every cash activity in the sleeve set, newest first.

        Each carries ``counts_toward_returns`` so a reader can tell income that
        feeds MWR/TWR from money that is only recorded.
        """
        if not sleeve_ids:
            return []
        traded = self._traded_symbols(sleeve_ids)
        rows = (
            self.db.query(CashActivity)
            .filter(CashActivity.sleeve_id.in_(sleeve_ids))
            .order_by(CashActivity.activity_date.desc(), CashActivity.id)
            .all()
        )
        return [
            {
                "id": row.id,
                "sleeve_id": row.sleeve_id,
                "activity_date": row.activity_date,
                "type": row.type,
                "symbol": row.symbol,
                "amount": float(row.amount),
                "notes": row.notes,
                "counts_toward_returns": _counts(row, traded),
            }
            for row in rows
        ]

    def income_flows(
        self,
        sleeve_ids: List[str],
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> List[Tuple[date, Decimal]]:
        """Net investment income per day, signed from the holder's side.

        Fees always count. Dividends, interest and tax withheld count only when
        paid on a security the sleeve set has traded: income on anything else
        (interest on the settlement fund, say) is a return on cash that this
        model does not hold, and counting it would credit the sleeve with gains
        on money it never had invested.
        """
        if not sleeve_ids:
            return []
        query = self.db.query(CashActivity).filter(
            CashActivity.sleeve_id.in_(sleeve_ids),
            CashActivity.type.in_(INCOME_TYPES),
        )
        if start_date is not None:
            query = query.filter(CashActivity.activity_date >= start_date)
        if end_date is not None:
            query = query.filter(CashActivity.activity_date <= end_date)
        activities = query.all()
        if not activities:
            return []

        traded = self._traded_symbols(sleeve_ids)
        daily: Dict[date, Decimal] = {}
        for activity in activities:
            if not _counts(activity, traded):
                continue
            daily[activity.activity_date] = daily.get(
                activity.activity_date, Decimal(0)
            ) + Decimal(str(activity.amount))
        return sorted(daily.items())

    def last_activity_date(self, sleeve_ids: List[str]) -> Optional[date]:
        """The latest date anything counted in returns happened: a trade, or
        income that feeds returns. Return windows that run "to the present"
        end here, so a dividend paid after the last trade is not left out."""
        if not sleeve_ids:
            return None
        latest = (
            self.db.query(func.max(Trade.trade_date))
            .filter(Trade.sleeve_id.in_(sleeve_ids))
            .scalar()
        )
        flows = self.income_flows(sleeve_ids)
        if flows and (latest is None or flows[-1][0] > latest):
            latest = flows[-1][0]
        return latest

    def _traded_symbols(self, sleeve_ids: List[str]) -> set:
        return {
            row[0]
            for row in self.db.query(Trade.symbol)
            .filter(Trade.sleeve_id.in_(sleeve_ids))
            .distinct()
        }

    def total_income(
        self,
        sleeve_ids: List[str],
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
    ) -> float:
        """Sum of ``income_flows`` over the window."""
        return float(
            sum(
                (
                    amount
                    for _, amount in self.income_flows(sleeve_ids, start_date, end_date)
                ),
                Decimal(0),
            )
        )


def _counts(activity: CashActivity, traded_symbols: set) -> bool:
    """Whether an activity is investment income or cost for its sleeve set."""
    if activity.type not in INCOME_TYPES:
        return False
    return (
        activity.type in ("FEE", MARGIN_INTEREST) or activity.symbol in traded_symbols
    )
