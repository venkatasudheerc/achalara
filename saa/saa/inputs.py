"""Freezing a run's inputs: what it computes from, copied once and never changed.

Read only through market data's views made for the engine (``md.security_close``,
``md.security_list``, ``md.macro_value``), as the engine's own login:

- every fund the policy version needs (its universe and its benchmark): each
  day's total return, from the adjusted closes, with the source of each day;
- every macro value as it was known on the run's day, so later revisions never
  leak into it.

A run is refused, with every reason, when a fund has no prices, or its last close
is more than STALE_DAYS before the run's day (a fund that stopped being tracked
stops updating), or no macro value was known on the day. The run's day is the
last day every fund has a close, unless one is named.

A digest of every frozen row is kept with the run; ``verify`` works the inputs out
again from today's data and says whether they still come out the same (Webull
rewrites past adjusted prices, which is why the copy is kept).
"""
import hashlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from sqlalchemy import insert, text
from sqlalchemy.orm import Session

from saa import clock
from saa.models import Run, RunMacro, RunReturn
from saa.policy import Rules

STALE_DAYS = 5  # calendar days: a long weekend plus a holiday

Closes = Dict[str, List[Tuple[date, Decimal, str]]]  # symbol → (day, close, source), oldest first
Returns = Dict[str, List[Tuple[date, Decimal, str]]]  # symbol → (day, return, source)
Macro = List[Tuple[str, date, Decimal, date]]  # code, observed, value, known from


class Refused(Exception):
    """The inputs are not complete enough to freeze; every reason is listed."""

    def __init__(self, reasons: List[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass
class Frozen:
    run: Run
    funds: Dict[str, Tuple[date, int, Dict[str, int]]] = field(default_factory=dict)  # first day, days, by source
    macro_series: int = 0
    macro_values: int = 0

    def lines(self) -> List[str]:
        out = [
            f"Run {self.run.id}: policy {self.run.policy_id} version {self.run.version}, "
            f"prices to {self.run.as_of.isoformat()}, macro values as known on {self.run.known_by.isoformat()}.",
        ]
        for symbol, (first, days, sources) in sorted(self.funds.items()):
            split = ", ".join(f"{n} {s}" for s, n in sorted(sources.items()))
            out.append(f"  {symbol:5} {days:6} daily returns from {first.isoformat()} ({split})")
        out.append(f"  Macro: {self.macro_values} values of {self.macro_series} series, as known that day.")
        out.append(f"  Digest {self.run.digest[:16]}…")
        return out


def read_closes(db: Session, symbols: List[str], as_of: Optional[date]) -> Closes:
    rows = db.execute(
        text(
            "select symbol, price_date, adj_close, source from md.security_close "
            "where symbol = any(:symbols) and (cast(:as_of as date) is null or price_date <= :as_of) "
            "order by symbol, price_date"
        ),
        {"symbols": symbols, "as_of": as_of},
    )
    out: Closes = {s: [] for s in symbols}
    for symbol, day, close, source in rows:
        out[symbol].append((day, Decimal(close), source))
    return out


def read_macro(db: Session, as_of: date, known_by: date) -> Macro:
    """Values for periods up to ``as_of``, as they were known on ``known_by``."""
    rows = db.execute(
        text(
            "select code, observed, value, known_from from md.macro_value "
            "where observed <= :as_of and known_from <= :known_by "
            "and (known_to is null or known_to >= :known_by) order by code, observed"
        ),
        {"as_of": as_of, "known_by": known_by},
    )
    return [(code, observed, Decimal(value), known_from) for code, observed, value, known_from in rows]


def run_day(closes: Closes, as_of: Optional[date]) -> Tuple[Optional[date], List[str]]:
    """The run's day, and what is wrong with the funds' prices for it."""
    reasons = [f"{s}: no prices in market data" for s, rows in closes.items() if not rows]
    last = {s: rows[-1][0] for s, rows in closes.items() if rows}
    if not last:
        return None, reasons
    day = as_of or min(last.values())
    for symbol, latest in sorted(last.items()):
        if latest < day - timedelta(days=STALE_DAYS):
            reasons.append(
                f"{symbol}: its last close is {latest.isoformat()}, more than {STALE_DAYS} days "
                f"before {day.isoformat()} (is it still tracked?)"
            )
    if as_of is None:
        newest = max(last.values())
        stale = [s for s, d in last.items() if d < newest - timedelta(days=STALE_DAYS)]
        for symbol in sorted(stale):
            reasons.append(
                f"{symbol}: its last close is {last[symbol].isoformat()}, more than {STALE_DAYS} days "
                f"before the others' ({newest.isoformat()}); is it still tracked?"
            )
        if stale:
            day = newest
    return day, reasons


def daily_returns(closes: Closes) -> Returns:
    """Each day's total return from the adjusted closes; the first day has none."""
    out: Returns = {}
    for symbol, rows in closes.items():
        out[symbol] = [
            (day, (close / before).quantize(Decimal("1e-10")) - 1, source)
            for (_, before, _), (day, close, source) in zip(rows, rows[1:])
        ]
    return out


def digest(rules: Rules, as_of: date, known_by: date, returns: Returns, macro: Macro) -> str:
    h = hashlib.sha256(f"{rules.policy_id}|{rules.version}|{as_of.isoformat()}|{known_by.isoformat()}\n".encode())
    for symbol in sorted(returns):
        for day, ret, source in returns[symbol]:
            h.update(f"R|{symbol}|{day.isoformat()}|{ret}|{source}\n".encode())
    for code, observed, value, known_from in macro:
        h.update(f"M|{code}|{observed.isoformat()}|{value}|{known_from.isoformat()}\n".encode())
    return h.hexdigest()


def _work_out(db: Session, rules: Rules, as_of: Optional[date], known_by: date):
    closes = read_closes(db, rules.symbols, as_of)
    day, reasons = run_day(closes, as_of)
    if day is None:
        raise Refused(reasons)
    closes = {s: [r for r in rows if r[0] <= day] for s, rows in closes.items()}
    if known_by < day:
        reasons.append(f"known by {known_by.isoformat()} is before the prices' day {day.isoformat()}")
    macro = read_macro(db, day, known_by)
    if not macro:
        reasons.append(f"no macro value was known on {known_by.isoformat()} (has the macro series job run?)")
    if reasons:
        raise Refused(reasons)
    returns = daily_returns(closes)
    return day, returns, macro


def freeze(
    db: Session,
    rules: Rules,
    as_of: Optional[date] = None,
    note: Optional[str] = None,
    known_by: Optional[date] = None,
) -> Frozen:
    """Freeze a run's inputs for a policy version; refused with reasons if incomplete.

    ``known_by`` is today unless a run for an earlier day names that day."""
    known_by = known_by or clock.today()
    day, returns, macro = _work_out(db, rules, as_of, known_by)
    run = Run(
        policy_id=rules.policy_id,
        version=rules.version,
        as_of=day,
        known_by=known_by,
        digest=digest(rules, day, known_by, returns, macro),
        note=note,
    )
    db.add(run)
    db.flush()
    db.execute(
        insert(RunReturn),
        [
            {"run_id": run.id, "symbol": s, "day": d, "ret": r, "source": src}
            for s, rows in returns.items()
            for d, r, src in rows
        ],
    )
    db.execute(
        insert(RunMacro),
        [
            {"run_id": run.id, "code": c, "observed": o, "value": v, "known_from": k}
            for c, o, v, k in macro
        ],
    )
    db.flush()
    frozen = Frozen(run, macro_series=len({m[0] for m in macro}), macro_values=len(macro))
    for symbol, rows in returns.items():
        sources: Dict[str, int] = {}
        for _, _, source in rows:
            sources[source] = sources.get(source, 0) + 1
        frozen.funds[symbol] = (rows[0][0] if rows else day, len(rows), sources)
    return frozen


def verify(db: Session, run: Run, rules: Rules) -> Tuple[bool, str]:
    """Whether today's data still gives the run's frozen inputs."""
    try:
        day, returns, macro = _work_out(db, rules, run.as_of, run.known_by)
    except Refused as refused:
        return False, f"Today's data cannot give the inputs again: {refused}"
    if digest(rules, day, run.known_by, returns, macro) == run.digest:
        return True, "Today's data gives exactly the inputs this run froze."
    return False, (
        "Today's data gives different inputs (a source rewrote its history, or a revision "
        "arrived late); the run's frozen copy is what it used."
    )
