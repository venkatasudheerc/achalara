"""What drove a period's gain or loss: the few things that moved it, each with
its amount and why, in a short list.

The period's gain is the one the Performance tab's row shows (closing less
opening less money moved, from the same daily series), and it is split into:

    a holding's part = its value at the close - its value at the opening
                       - what was paid for it + what its sales brought in

with options together, dividends and interest together, and margin interest
and fees together. What the holdings cannot account for is its own part, so the
parts always add up to the gain, and it is named when it is large.

**Shares come from the trades, prices from the custodian.** A holding's shares
on a day are the rebuild's reading of the trades on file (``perf.daily_position``),
so a delivery the custodian's daily snapshot shows a day late can neither make
nor lose money here; its price that day is the custodian's own where it
recorded one (``perf.daily_holding``), else the price the rebuild valued it at.
That reading exists for every day of the record, so periods before an account
was linked are explained too, from the same figures as their rebuilt totals.

Only what matters is said: a flat period (under ``FLAT_SHARE`` of the opening
value) is not explained, and only parts of at least ``NAMED_SHARE`` of the gain
are named. Code rules pick the parts and write the words; no model, no advice.
Worked out on each request, never stored.
"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func

from app.connectors.models import is_option_symbol
from app.models.cash_activity import MARGIN_INTEREST, CashActivity
from app.models.perf import DailyHolding, DailyPosition, DailyValuation
from app.models.trade import Trade
from app.services.corporate_actions import ASSIGNMENT_NOTE, EXPIRY_NOTE, adjusted_trades
from app.services.opening_position import NOT_OPENING
from app.services.performance_stats_service import PerformanceStatsService

FLAT_SHARE = Decimal("0.0025")  # a gain or loss under this share of the opening is not explained
NAMED_SHARE = Decimal("0.20")  # a part under this share of the gain is not named
MOST_SHARE = Decimal("0.50")  # one part over this share is "mostly"
MAX_NAMED = 4

INCOME_TYPES = ("DIVIDEND", "INTEREST")
COST_TYPES = (MARGIN_INTEREST, "FEE", "WITHHOLDING")
ZERO = Decimal(0)


def worth_explaining(gain: float, opening: float) -> bool:
    """Whether a period moved enough to be explained: the one rule, used by the
    period table to offer the explanation and by the explanation itself."""
    base = abs(Decimal(str(opening)))
    return base > 0 and abs(Decimal(str(gain))) >= FLAT_SHARE * base


def _label(symbol: str) -> str:
    """A ticker as it is, a fund kept under its name in words."""
    if symbol.startswith("#"):
        return " ".join(w.capitalize() if not any(c.isdigit() for c in w) else w for w in symbol[1:].split())
    return symbol


def _shares(quantity: Decimal) -> str:
    return f"{quantity:,.0f}" if quantity == quantity.to_integral_value() else f"{quantity:,.3f}"


def _underlying(symbol: str) -> Optional[str]:
    from app.services.portal_service import option_parts

    parts = option_parts(symbol)
    return parts["underlying"] if parts else None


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
                  "available": False, "reason": None, "summary": None, "lines": [], "drivers": []}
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
        # Only accounts whose record covers both ends: one that joins in the
        # period brings what it held (never a gain, inside the row's money
        # moved), and its trades from before its record began are not this
        # period's.
        covered = {
            row[0]
            for row in self.db.query(DailyValuation.account_id).filter(
                DailyValuation.account_id.in_({r.account.id for r in refs}),
                DailyValuation.as_of_date.in_((opened_on, closed_on)),
                DailyValuation.sleeve_id.is_(None),
            ).group_by(DailyValuation.account_id).having(func.count() == 2)
        }
        refs = [r for r in refs if r.account.id in covered]
        account_ids = list(dict.fromkeys(r.account.id for r in refs))
        sleeve_ids = [r.sleeve.id for r in refs]
        if not self._positions_read(account_ids, sleeve_ids, strategy_id, (opened_on, closed_on)):
            return {**answer, "reason": "Not worked out for these dates yet: the next rebuild of the record fills it in."}

        parts = self._parts(account_ids, sleeve_ids, opened_on, closed_on)
        untraced = gain - sum((p["amount"] for p in parts), ZERO)
        if abs(untraced) >= Decimal("0.01"):
            parts.append({"kind": "untraced", "label": "Not traced to a holding", "amount": untraced,
                          "why": "the custodian's figures and the trades on file differ"})
        lead, lines = self._words(gain, parts)
        ordered = sorted(parts, key=lambda p: -abs(p["amount"]))
        return {
            **answer,
            "available": True,
            "summary": lead,
            "lines": [{**p, "amount": float(p["amount"])} for p in lines],
            "drivers": [{**p, "amount": float(p["amount"])} for p in ordered if p["amount"]],
        }

    # -- the parts -----------------------------------------------------------

    def _positions_read(self, account_ids, sleeve_ids, strategy_id, days) -> bool:
        """Each account's holdings are known on both days wherever it held any:
        read by the rebuild from the trades, or recorded by the custodian (an
        account whose record is its holdings, with no trades on file, such as a
        401(k)). Three reads in all, whatever the number of accounts."""
        valued = self.db.query(DailyValuation.account_id, DailyValuation.as_of_date).filter(
            DailyValuation.account_id.in_(account_ids),
            DailyValuation.as_of_date.in_(days),
            DailyValuation.securities_value != 0,
            DailyValuation.sleeve_id.is_(None) if strategy_id is None else DailyValuation.sleeve_id.in_(sleeve_ids),
        ).distinct().all()
        known = set()
        for table in (DailyPosition, DailyHolding):
            known |= set(
                self.db.query(table.account_id, table.as_of_date).filter(
                    table.account_id.in_(account_ids), table.as_of_date.in_(days),
                ).distinct().all()
            )
        return all(tuple(row) in known for row in valued)

    def _parts(self, account_ids, sleeve_ids, opened_on: date, closed_on: date) -> List[Dict]:
        days = (opened_on, closed_on)
        held: Dict[str, Dict[date, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        rebuilt: Dict[Tuple[str, date], Decimal] = {}
        read = set()
        for p in self.db.query(DailyPosition).filter(
            DailyPosition.sleeve_id.in_(sleeve_ids), DailyPosition.as_of_date.in_(days),
        ):
            held[p.symbol][p.as_of_date] += Decimal(str(p.quantity))
            rebuilt.setdefault((p.symbol, p.as_of_date), Decimal(str(p.price)))
            read.add((p.account_id, p.as_of_date))
        # The custodian's own price wins on a day it recorded one; and for an
        # account the rebuild read nothing for that day (its record is its
        # holdings), the custodian's shares stand in.
        recorded: Dict[Tuple[str, date], Decimal] = {}
        for h in self.db.query(DailyHolding).filter(
            DailyHolding.account_id.in_(account_ids), DailyHolding.as_of_date.in_(days),
            DailyHolding.sleeve_id.in_(sleeve_ids),
        ):
            if not h.quantity:
                continue
            recorded[(h.symbol, h.as_of_date)] = Decimal(str(h.market_value)) / Decimal(str(h.quantity))
            if (h.account_id, h.as_of_date) not in read:
                held[h.symbol][h.as_of_date] += Decimal(str(h.quantity))

        def price_of(symbol: str, day: date) -> Decimal:
            return recorded.get((symbol, day), rebuilt.get((symbol, day), ZERO))

        stored = self.db.query(Trade).filter(
            Trade.sleeve_id.in_(sleeve_ids or [""]), Trade.trade_date > opened_on,
            Trade.trade_date <= closed_on, NOT_OPENING,
        ).order_by(Trade.trade_date, Trade.id).all()
        notes = {t.id: t.notes or "" for t in stored}
        # Read as the rebuild reads them: today's tickers and shares.
        trades = adjusted_trades(self.db, stored)
        paid: Dict[str, Decimal] = defaultdict(Decimal)
        bought: Dict[str, list] = defaultdict(list)
        sold: Dict[str, list] = defaultdict(list)
        assigned_contracts: Dict[str, int] = defaultdict(int)
        assigned_days: set = set()
        expired = 0
        for t in trades:
            cash = t.quantity * t.price
            # What was paid in counts against the holding; what a sale brought in, for it.
            paid[t.symbol] += -(cash + t.commission) if t.action == "BUY" else cash - t.commission
            (bought if t.action == "BUY" else sold)[t.symbol].append(t)
            if is_option_symbol(t.symbol):
                if t.option_assigned or notes.get(t.id, "").startswith(ASSIGNMENT_NOTE):
                    assigned_contracts[t.symbol] += int(t.quantity)
                    assigned_days.add((_underlying(t.symbol), t.trade_date))
                elif notes.get(t.id, "").startswith(EXPIRY_NOTE):
                    expired += int(t.quantity)

        income, costs = ZERO, ZERO
        for kind, amount in self.db.query(CashActivity.type, CashActivity.amount).filter(
            CashActivity.sleeve_id.in_(sleeve_ids or [""]), CashActivity.activity_date > opened_on,
            CashActivity.activity_date <= closed_on,
        ):
            if kind in INCOME_TYPES:
                income += Decimal(str(amount))
            elif kind in COST_TYPES:
                costs += Decimal(str(amount))

        amounts: Dict[str, Decimal] = {}
        for symbol in set(held) | set(paid):
            q0, q1 = held[symbol][opened_on], held[symbol][closed_on]
            amounts[symbol] = q1 * price_of(symbol, closed_on) - q0 * price_of(symbol, opened_on) + paid.get(symbol, ZERO)

        # An assigned contract and the shares it delivered are one event: its
        # part goes into those shares, so the line says what it came to.
        folded: Dict[str, int] = defaultdict(int)
        options, unfolded = ZERO, 0
        for symbol in [s for s in amounts if is_option_symbol(s)]:
            under = _underlying(symbol)
            if symbol in assigned_contracts and under:
                amounts[under] = amounts.get(under, ZERO) + amounts.pop(symbol)
                folded[under] += assigned_contracts[symbol]
            else:
                options += amounts.pop(symbol)
                unfolded += 1

        parts: List[Dict] = []
        for symbol, amount in amounts.items():
            parts.append({"kind": "holding", "label": _label(symbol), "amount": amount,
                          "why": self._why(symbol, held[symbol][opened_on], price_of(symbol, opened_on),
                                           price_of(symbol, closed_on), bought.get(symbol, []),
                                           sold.get(symbol, []), folded.get(symbol, 0), assigned_days)})
        if options:
            said = [f"{expired} contract{'s' if expired != 1 else ''} expired"] if expired else []
            parts.append({"kind": "options", "label": "Options", "amount": options, "why": ", ".join(said)})
        if income:
            parts.append({"kind": "income", "label": "Dividends and interest", "amount": income, "why": ""})
        if costs:
            parts.append({"kind": "costs", "label": "Margin interest and fees", "amount": costs, "why": ""})
        return parts

    @staticmethod
    def _why(symbol, q0, p0, p1, buys, sells, contracts: int, assigned_days) -> str:
        """What happened to a holding: its price move while held, and the trades
        (by assignment where an option delivered or took the shares)."""
        said: List[str] = []
        if q0 and p0 and p1:
            change = p1 / p0 - 1
            if abs(change) >= Decimal("0.005"):
                said.append(f"{'rose' if change > 0 else 'fell'} {abs(change) * 100:.0f}%")
        for trades, verb, by in ((buys, "bought", "delivered"), (sells, "sold", "called away")):
            # Delivered: marked so by the assignment rule, or on the day (or the
            # day after) a contract on these shares was assigned.
            def by_assignment(t):
                return bool(t.delivered_by) or any(
                    (symbol, t.trade_date - timedelta(days=lag)) in assigned_days for lag in (0, 1)
                )

            plain = [t for t in trades if not by_assignment(t)]
            delivered = [t for t in trades if by_assignment(t)]
            for group, word in ((delivered, by), (plain, verb)):
                if not group:
                    continue
                shares = sum((t.quantity for t in group), ZERO)
                prices = {t.price for t in group}
                at = f" at ${prices.pop():,.2f}" if len(prices) == 1 else ""
                said.append(f"{_shares(shares)} {word} by assignment{at}" if group is delivered else f"{word} {_shares(shares)}{at}")
        if contracts and not any("assignment" in w for w in said):
            said.append(f"{contracts} contract{'s' if contracts != 1 else ''} assigned")
        return "; ".join(said)

    # -- the words -------------------------------------------------------------

    @staticmethod
    def _words(gain: Decimal, parts: Sequence[Dict]) -> Tuple[str, List[Dict]]:
        """A lead of a few words, and the parts worth naming: those pushing the
        same way as the gain first, then what pulled the other way."""
        size = abs(gain)
        named = [p for p in parts if abs(p["amount"]) >= NAMED_SHARE * size]
        along = sorted([p for p in named if (p["amount"] >= 0) == (gain >= 0)], key=lambda p: -abs(p["amount"]))
        against = sorted([p for p in named if (p["amount"] >= 0) != (gain >= 0)], key=lambda p: -abs(p["amount"]))
        lines = (along + against)[:MAX_NAMED]
        if not along:
            return "Spread across many holdings; none stood out.", lines
        top = along[0]
        if abs(top["amount"]) > MOST_SHARE * size:
            if top["kind"] == "untraced":
                return "Most of it is not traced to a holding.", lines
            return f"Mostly {top['label'] if top['kind'] == 'holding' else top['label'].lower()}.", lines
        return f"{' and '.join(p['label'] for p in along[:2])}.", lines
