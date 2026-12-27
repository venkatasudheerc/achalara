"""What drove a period's gain or loss, said in a sentence or two.

The period's gain is the one the Performance tab's row shows (closing less
opening less money moved, from the same daily series), and it is split into
what the custodian's recorded holdings and the cash rows say moved it:

    a holding's part = its value at the close - its value at the opening
                       - what was paid for it + what its sales brought in

with options together, dividends and interest together, and margin interest
and fees together. What the holdings cannot account for is its own part, so the
parts always add up to the gain, and it is named when it is large.

Only what matters is said: a flat period (a gain or loss under ``FLAT_SHARE`` of
the opening value) is not explained at all, and within a period only a part of
at least ``NAMED_SHARE`` of the gain is named. Code rules pick the parts and
write the words; no model writes or reads anything. Facts only, no advice.

It needs the custodian's holdings on the day before the period and on its last
day (``perf.daily_holding``, recorded from when an account was linked): before
that there is nothing to name holdings from, and it says so instead.
"""
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Dict, List, Optional, Sequence

from app.connectors.models import is_option_symbol
from app.models.cash_activity import MARGIN_INTEREST, CashActivity
from app.models.perf import DailyHolding, DailyValuation
from app.models.trade import Trade
from app.services.opening_position import NOT_OPENING
from app.services.performance_stats_service import PerformanceStatsService

FLAT_SHARE = Decimal("0.0025")  # a gain or loss under this share of the opening is not explained
NAMED_SHARE = Decimal("0.20")  # a part under this share of the gain is not named
MOST_SHARE = Decimal("0.50")  # one part over this share is "mostly"
MAX_NAMED = 3

INCOME_TYPES = ("DIVIDEND", "INTEREST")
COST_TYPES = (MARGIN_INTEREST, "FEE", "WITHHOLDING")
ZERO = Decimal(0)


def worth_explaining(gain: float, opening: float) -> bool:
    """Whether a period moved enough to be explained: the one rule, used by the
    period table to offer the explanation and by the explanation itself."""
    base = abs(Decimal(str(opening)))
    return base > 0 and abs(Decimal(str(gain))) >= FLAT_SHARE * base


def _money(value: Decimal) -> str:
    return f"{'+' if value >= 0 else '−'}${abs(value):,.2f}"


def _label(symbol: str) -> str:
    """A ticker as it is, a fund kept under its name in words."""
    if symbol.startswith("#"):
        return " ".join(w.capitalize() if not any(c.isdigit() for c in w) else w for w in symbol[1:].split())
    return symbol


def _join(parts: List[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


class PeriodDriversService:
    def __init__(self, portal):
        self.portal = portal
        self.db = portal.db

    def drivers(
        self,
        start: date,
        end: date,
        account_id: Optional[str] = None,
        strategy_id: Optional[str] = None,
    ) -> Dict:
        refs = self.portal._refs(account_id, strategy_id)
        series, _ = self.portal._series(refs, whole_accounts=strategy_id is None)
        days = [d for d in series if start <= d.date <= end]
        answer = {"period_start": start, "period_end": end, "gain": 0.0, "explain": False,
                  "available": False, "reason": None, "summary": None, "drivers": []}
        if not days:
            return {**answer, "reason": "Nothing is on record for these dates."}
        before = [d for d in series if d.date < days[0].date]
        opening = before[-1].total if before else PerformanceStatsService._opening(series, days[0])
        gain = days[-1].total - opening - sum((d.net_flow for d in days), ZERO)
        answer.update(gain=float(gain), explain=worth_explaining(float(gain), float(opening)))
        if not answer["explain"]:
            return answer
        if not before:
            return {**answer, "reason": "The record starts in this period, so there is nothing to compare with."}
        opened_on, closed_on = before[-1].date, days[-1].date
        account_ids = list(dict.fromkeys(r.account.id for r in refs))
        sleeve_ids = [r.sleeve.id for r in refs]
        if not self._holdings_recorded(account_ids, sleeve_ids, strategy_id, (opened_on, closed_on)):
            return {**answer, "reason": "The custodian's holdings are not recorded for these dates, "
                                        "so what moved them cannot be named."}

        parts = self._parts(account_ids, sleeve_ids, strategy_id, opened_on, closed_on)
        untraced = gain - sum((p["amount"] for p in parts), ZERO)
        if untraced:
            parts.append({"kind": "untraced", "label": "Not traced to a holding", "amount": untraced, "change_pct": None})
        summary = self._summary(gain, parts)
        named = sorted(parts, key=lambda p: -abs(p["amount"]))
        return {
            **answer,
            "available": True,
            "summary": summary,
            "drivers": [{**p, "amount": float(p["amount"])} for p in named if p["amount"]],
        }

    # -- the parts -----------------------------------------------------------

    def _holdings_recorded(self, account_ids, sleeve_ids, strategy_id, days) -> bool:
        """The custodian recorded holdings on both days wherever it held any:
        an account with securities that day and no holdings listed cannot be
        split. Two reads in all, whatever the number of accounts."""
        valued = self.db.query(DailyValuation.account_id, DailyValuation.as_of_date).filter(
            DailyValuation.account_id.in_(account_ids),
            DailyValuation.as_of_date.in_(days),
            DailyValuation.securities_value != 0,
            DailyValuation.sleeve_id.is_(None) if strategy_id is None else DailyValuation.sleeve_id.in_(sleeve_ids),
        ).distinct().all()
        listed = set(
            self.db.query(DailyHolding.account_id, DailyHolding.as_of_date).filter(
                DailyHolding.account_id.in_(account_ids), DailyHolding.as_of_date.in_(days),
            ).distinct().all()
        )
        return all(tuple(row) in listed for row in valued)

    def _parts(self, account_ids, sleeve_ids, strategy_id, opened_on: date, closed_on: date) -> List[Dict]:
        value: Dict[str, Dict[date, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        price: Dict[str, Dict[date, Decimal]] = defaultdict(dict)
        holdings = self.db.query(DailyHolding).filter(
            DailyHolding.account_id.in_(account_ids),
            DailyHolding.as_of_date.in_([opened_on, closed_on]),
        )
        if strategy_id is not None:
            holdings = holdings.filter(DailyHolding.sleeve_id.in_(sleeve_ids))
        for h in holdings:
            value[h.symbol][h.as_of_date] += Decimal(str(h.market_value))
            if h.price is not None:
                price[h.symbol][h.as_of_date] = Decimal(str(h.price))

        traded: Dict[str, Decimal] = defaultdict(Decimal)
        for t in self.db.query(Trade).filter(
            Trade.sleeve_id.in_(sleeve_ids or [""]), Trade.trade_date > opened_on,
            Trade.trade_date <= closed_on, NOT_OPENING,
        ):
            cash = Decimal(str(t.quantity)) * Decimal(str(t.price))
            fee = Decimal(str(t.commission or 0))
            # What was paid in counts against the holding; what a sale brought in, for it.
            traded[t.symbol] += -(cash + fee) if t.action == "BUY" else cash - fee

        income, costs = ZERO, ZERO
        for kind, amount in self.db.query(CashActivity.type, CashActivity.amount).filter(
            CashActivity.sleeve_id.in_(sleeve_ids or [""]), CashActivity.activity_date > opened_on,
            CashActivity.activity_date <= closed_on,
        ):
            if kind in INCOME_TYPES:
                income += Decimal(str(amount))
            elif kind in COST_TYPES:
                costs += Decimal(str(amount))

        parts: List[Dict] = []
        options = ZERO
        for symbol in set(value) | set(traded):
            # .get, never [] on the defaultdict: that would mark every holding as traded.
            amount = value[symbol][closed_on] - value[symbol][opened_on] + traded.get(symbol, ZERO)
            if is_option_symbol(symbol):
                options += amount
                continue
            start, finish = price[symbol].get(opened_on), price[symbol].get(closed_on)
            change = float(finish / start - 1) if start and finish and symbol not in traded else None
            parts.append({"kind": "holding", "label": _label(symbol), "amount": amount, "change_pct": change})
        if options:
            parts.append({"kind": "options", "label": "Options", "amount": options, "change_pct": None})
        if income:
            parts.append({"kind": "income", "label": "Dividends and interest", "amount": income, "change_pct": None})
        if costs:
            parts.append({"kind": "costs", "label": "Margin interest and fees", "amount": costs, "change_pct": None})
        return parts

    # -- the words -------------------------------------------------------------

    @staticmethod
    def _phrase(part: Dict) -> str:
        money = _money(part["amount"])
        if part["kind"] == "holding" and part["change_pct"] is not None:
            moved = "rose" if part["change_pct"] >= 0 else "fell"
            return f"{part['label']}, which {moved} {abs(part['change_pct']) * 100:.0f}% ({money})"
        if part["kind"] == "untraced":
            return f"{money} not traced to a holding"
        names = {"options": "options", "income": "dividends and interest", "costs": "margin interest and fees"}
        return f"{names.get(part['kind'], part['label'])} ({money})"

    def _summary(self, gain: Decimal, parts: Sequence[Dict]) -> str:
        size = abs(gain)
        named = [p for p in parts if abs(p["amount"]) >= NAMED_SHARE * size]
        along = sorted([p for p in named if (p["amount"] >= 0) == (gain >= 0)], key=lambda p: -abs(p["amount"]))[:MAX_NAMED]
        against = sorted([p for p in named if (p["amount"] >= 0) != (gain >= 0)], key=lambda p: -abs(p["amount"]))[:MAX_NAMED]
        lead = f"{'Up' if gain >= 0 else 'Down'} ${size:,.2f}"
        if not along:
            return f"{lead}, spread across many holdings; none stood out."
        how = "mostly from" if abs(along[0]["amount"]) > MOST_SHARE * size else "from"
        text = f"{lead}, {how} {_join([self._phrase(p) for p in along])}."
        if against:
            text += f" Partly offset by {_join([self._phrase(p) for p in against])}."
        return text
