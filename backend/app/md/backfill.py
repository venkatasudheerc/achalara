"""Older fund prices: adjusted closes from before Webull's history begins.

Webull's daily bars reach back about five years. A fund's years before that come
from Yahoo's adjusted close (splits and dividends, a total return, the same kind
of series as Webull's), loaded once by hand (``python -m app.cli md-backfill``):

- each fund's whole history is fetched, and the answer kept in ``source_file``;
- its closes replace that fund's earlier ones from the same source
  (``price_adj_backfill``), since Yahoo, like Webull, rescales the past after each
  dividend;
- the checks below are worked out and stored (``price_adj_backfill_check``).

Nothing here touches ``price_adj_daily``. The two series meet only in the view
``md.security_close``, for a fund whose checks passed, scaled on each read so
they meet on Webull's first day.

A fund is joined when, over the days both sources have:
- its daily returns agree within DAY_GAP on all but DAYS_APART_LIMIT of the days
  (the newest SETTLE_DAYS left out, while a fresh dividend reaches both sources);
- its annual return agrees within YEAR_GAP;
and, before Webull's first day, it has no move past MOVE_LIMIT and no run of
more than GAP_LIMIT weekdays without a close; and the fund company's published
yearly returns agree, where they can be read (``issuer``). The limits are
starting values, to be set on the first real load.
"""
import gzip
import hashlib
import json
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Callable, Dict, List, Optional, Sequence

from sqlalchemy.orm import Session

from app.md import issuer
from app.md.closes import tracked
from app.md.jobs import tracked_run
from app.md.models import (
    PriceAdjBackfill,
    PriceAdjBackfillCheck,
    PriceAdjDaily,
    SecuritySymbol,
    SourceFile,
    US_MARKET,
)
from app.utils import yahoo_chart

logger = logging.getLogger(__name__)

JOB = "md_backfill"
SOURCE = "yahoo"
START = date(1990, 1, 1)  # before any of the funds began
PACE_SECONDS = 1.0  # one request a second: the source is free and unofficial

DAY_GAP = 0.001  # 0.1 percentage point
DAYS_APART_LIMIT = 0.01  # at most 1% of the overlapping days further apart than that
YEAR_GAP = 0.0025  # 0.25 percentage point a year
MOVE_LIMIT = 0.25  # no fund moves 25% in a day; a move that size is a data error
GAP_LIMIT = 5  # weekdays in a row with no close (9/11 closed the market for four)
MIN_OVERLAP = 250  # about a year of days both sources have
# The newest days both sources have are left out of the comparison: a fresh dividend can
# reach one source's adjusted series a few days before the other's.
SETTLE_DAYS = 10

# Where each kind of fetched file is kept in source_file (its source column).
ISHARES_SOURCE = "ishares_returns"
SSGA_NAV_SOURCE = "ssga_nav"
SSGA_DISTRIBUTIONS_SOURCE = "ssga_distributions"

# The fund company's check: agrees or not_available lets a fund join.
ISSUER_OK = ("agrees", "not_available")


@dataclass
class Outcome:
    symbol: str
    closes: int
    check: Optional[PriceAdjBackfillCheck]
    problem: Optional[str] = None

    def line(self) -> str:
        if self.problem:
            return f"{self.symbol}: {self.problem}"
        c = self.check
        first = c.first_day.isoformat() if c.first_day else "?"
        state = "joined" if c.joined else "not joined"
        return (
            f"{self.symbol}: {self.closes} closes from {first}; {state}. "
            f"{c.note or ''}".strip()
        )


def _weekdays_missing(earlier: date, later: date) -> int:
    """Weekdays strictly between two dates."""
    count, day = 0, earlier + timedelta(days=1)
    while day < later:
        if day.weekday() < 5:
            count += 1
        day += timedelta(days=1)
    return count


def _returns(series: Dict[date, Decimal], days: Sequence[date]) -> Dict[date, float]:
    out = {}
    for before, day in zip(days, days[1:]):
        out[day] = float(series[day]) / float(series[before]) - 1
    return out


def _annual(series: Dict[date, Decimal], first: date, last: date) -> float:
    years = (last - first).days / 365.25
    return (float(series[last]) / float(series[first])) ** (1 / years) - 1


def check(
    db: Session,
    security_id: str,
    company: Optional[issuer.Growth] = None,
    expects_company: bool = False,
    source: str = SOURCE,
    now: Optional[datetime] = None,
) -> PriceAdjBackfillCheck:
    """Work out and store whether a fund's older closes may be joined to Webull's.

    ``company`` is the fund company's yearly growth (``issuer``); without it, a fund
    the company publishes for (``expects_company``) waits, and any other is judged
    on the price checks alone.
    """
    now = now or datetime.now(timezone.utc)
    webull = {
        r.price_date: r.adj_close
        for r in db.query(PriceAdjDaily).filter(PriceAdjDaily.security_id == security_id)
    }
    older = {
        r.price_date: r.adj_close
        for r in db.query(PriceAdjBackfill).filter(
            PriceAdjBackfill.security_id == security_id, PriceAdjBackfill.source == source
        )
    }
    row = db.get(PriceAdjBackfillCheck, (security_id, source)) or PriceAdjBackfillCheck(
        security_id=security_id, source=source
    )
    db.add(row)
    row.checked_at = now
    row.first_day = min(older) if older else None
    row.webull_from = min(webull) if webull else None
    common = sorted(set(webull) & set(older))[:-SETTLE_DAYS]
    row.overlap_days = len(common)
    row.days_apart_share = row.worst_day_gap = row.year_gap = row.longest_gap = None
    row.issuer_years = row.issuer_gap = row.issuer_drift = None
    row.webull_off_years = row.webull_misses = None
    row.impossible_days = 0
    reasons: List[str] = []
    overlap: List[str] = []  # the two sources disagree where both have closes
    day_gaps: Dict[date, float] = {}

    if len(common) < MIN_OVERLAP:
        reasons.append(f"only {len(common)} days in common with Webull (needs {MIN_OVERLAP})")
    else:
        ours, theirs = _returns(webull, common), _returns(older, common)
        day_gaps = {d: abs(ours[d] - theirs[d]) for d in ours}
        apart = sum(1 for g in day_gaps.values() if g > DAY_GAP) / len(day_gaps)
        row.days_apart_share = Decimal(f"{apart:.6f}")
        row.worst_day_gap = Decimal(f"{max(day_gaps.values()):.6f}")
        year_gap = abs(_annual(webull, common[0], common[-1]) - _annual(older, common[0], common[-1]))
        row.year_gap = Decimal(f"{year_gap:.6f}")
        if apart > DAYS_APART_LIMIT:
            overlap.append(
                f"daily returns differ by more than {DAY_GAP:.1%} on {apart:.1%} of common days"
            )
        if year_gap > YEAR_GAP:
            overlap.append(f"annual return differs by {year_gap:.2%} over the common days")

    before = sorted(d for d in older if row.webull_from is None or d <= row.webull_from)
    moves = _returns(older, before)
    row.impossible_days = sum(1 for r in moves.values() if abs(r) > MOVE_LIMIT)
    if row.impossible_days:
        worst = max(moves, key=lambda d: abs(moves[d]))
        reasons.append(
            f"{row.impossible_days} day(s) moving more than {MOVE_LIMIT:.0%} "
            f"(the largest {moves[worst]:+.1%} on {worst.isoformat()})"
        )
    gaps_before = [(_weekdays_missing(a, b), b) for a, b in zip(before, before[1:])]
    if gaps_before:
        longest, at = max(gaps_before)
        row.longest_gap = longest
        if longest > GAP_LIMIT:
            reasons.append(f"{longest} weekdays with no close before {at.isoformat()}")

    if company is not None:
        result = issuer.compare(
            company,
            {d: float(c) for d, c in older.items()},
            {d: float(c) for d, c in webull.items()},
            now.year,
        )
        row.issuer, row.issuer_years = result.status, result.years or None
        if result.gap is not None:
            row.issuer_gap = Decimal(f"{result.gap:.6f}")
            row.issuer_drift = Decimal(f"{result.drift:.6f}")
        if result.status == "differs":
            reasons.append(result.note)
        elif result.status == "not_available":
            reasons.append(f"the fund company's figures could not be compared ({result.note})")
        if result.webull_off_years:
            row.webull_off_years = ",".join(str(y) for y in result.webull_off_years)
            misses = sorted(
                d for d, g in day_gaps.items() if g > DAY_GAP and d.year in result.webull_off_years
            )
            row.webull_misses = ",".join(d.isoformat() for d in misses) or None
        if result.status == "agrees" and result.webull_off_years:
            # The company sides with the older source: Webull's own series is what is off,
            # so the two sources' disagreement where both have closes does not count.
            overlap = []
    elif expects_company:
        row.issuer = "not_run"
        reasons.append("the fund company's file could not be fetched or read; run again")
    else:
        row.issuer = "not_available"

    reasons = overlap + reasons
    row.joined = not reasons and row.issuer in ISSUER_OK
    notes = list(reasons)
    if row.webull_off_years:
        years = row.webull_off_years.replace(",", ", ")
        missed = f"Webull's adjusted closes miss what the fund company reports in {years}"
        if row.webull_misses:
            missed += f" ({len(row.webull_misses.split(','))} days listed)"
        notes.append(missed)
    if not notes:
        notes.append(
            "all checks agree"
            + ("" if row.issuer == "agrees" else " (no fund company figures for this fund)")
        )
    row.note = "; ".join(notes)[:500]
    db.flush()
    return row


class BackfillService:
    """Load funds' older closes from Yahoo and check them against Webull's."""

    def __init__(
        self,
        db: Session,
        fetch: Optional[Callable] = None,
        sleep: Callable[[float], None] = time.sleep,
        issuer_fetch: Optional[Callable[[str], bytes]] = None,
    ):
        self.db = db
        self._fetch = fetch or yahoo_chart.fetch
        self._issuer_fetch = issuer_fetch or issuer.download
        self._sleep = sleep
        self._fetched: Dict[str, bytes] = {}  # company files fetched in this run

    def _security_id(self, symbol: str) -> Optional[str]:
        link = (
            self.db.query(SecuritySymbol)
            .filter(SecuritySymbol.market_code == US_MARKET, SecuritySymbol.symbol == symbol)
            .first()
        )
        return link.security_id if link else None

    def _keep(self, source: str, name: str, content: bytes, as_of: date, rows: int, now: datetime) -> SourceFile:
        """Keep a fetched file as it came (one per source, name and day)."""
        stored = (
            self.db.query(SourceFile)
            .filter(SourceFile.source == source, SourceFile.name == name, SourceFile.as_of == as_of)
            .first()
        )
        if stored is None:
            stored = SourceFile(source=source, name=name, as_of=as_of)
            self.db.add(stored)
        stored.content = gzip.compress(content)
        stored.sha256 = hashlib.sha256(content).hexdigest()
        stored.rows = rows
        stored.fetched_at = now
        self.db.flush()
        return stored

    def _kept(self, source: str, name: str) -> Optional[bytes]:
        """The latest file kept under a source and name."""
        stored = (
            self.db.query(SourceFile)
            .filter(SourceFile.source == source, SourceFile.name == name)
            .order_by(SourceFile.as_of.desc())
            .first()
        )
        return gzip.decompress(stored.content) if stored else None

    def _company_file(self, source: str, name: str, url: str, fetch: bool, run, now: datetime) -> Optional[bytes]:
        if not fetch:
            return self._kept(source, name)
        if name in self._fetched:
            return self._fetched[name]
        self._sleep(PACE_SECONDS)
        try:
            content = self._issuer_fetch(url)
        finally:
            if run is not None:
                run.requests += 1
        self._keep(source, name, content, now.date(), 0, now)
        self._fetched[name] = content
        return content

    def _company(self, symbol: str, fetch: bool, run=None, now: Optional[datetime] = None) -> Optional[issuer.Growth]:
        """The fund company's yearly growth for a fund: fetched and kept, or read
        from the file last kept. None when it cannot be had."""
        now = now or datetime.now(timezone.utc)
        company, fund_id = issuer.FUNDS[symbol]
        try:
            if company == "ishares":
                content = self._company_file(
                    ISHARES_SOURCE, symbol, issuer.ISHARES_URL.format(id=fund_id), fetch, run, now
                )
                return issuer.ishares_yearly(content) if content else None
            nav = self._company_file(
                SSGA_NAV_SOURCE, symbol, issuer.SSGA_NAV_URL.format(id=fund_id), fetch, run, now
            )
            paid = self._company_file(
                SSGA_DISTRIBUTIONS_SOURCE, "SPDR", issuer.SSGA_DISTRIBUTIONS_URL, fetch, run, now
            )
            if not nav or not paid:
                return None
            return issuer.ssga_yearly(nav, issuer.ssga_distributions(paid, symbol))
        except Exception as exc:  # noqa: BLE001
            logger.warning("The fund company's figures for %s could not be read: %s", symbol, exc)
            return None

    def load(self, symbols: Optional[Sequence[str]] = None, now: Optional[datetime] = None) -> List[Outcome]:
        """Fetch, keep, store and check each fund (every tracked fund when none is named)."""
        now = now or datetime.now(timezone.utc)
        names = list(symbols) if symbols else [s for s, _ in tracked(self.db)]
        outcomes: List[Outcome] = []
        with tracked_run(self.db, JOB) as run:
            for i, symbol in enumerate(names):
                if i:
                    self._sleep(PACE_SECONDS)
                security_id = self._security_id(symbol)
                if security_id is None:
                    outcomes.append(Outcome(symbol, 0, None, "not in market data"))
                    continue
                try:
                    payload = self._fetch(symbol, START)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Older closes for %s could not be fetched: %s", symbol, exc)
                    outcomes.append(Outcome(symbol, 0, None, "Yahoo did not answer"))
                    continue
                finally:
                    run.requests += 1
                closes = yahoo_chart.parse_adjusted(payload)
                if not closes:
                    outcomes.append(Outcome(symbol, 0, None, "Yahoo sent no adjusted closes"))
                    continue
                content = json.dumps(payload, sort_keys=True).encode()
                stored = self._keep(SOURCE, symbol, content, closes[-1][0], len(closes), now)
                self.db.query(PriceAdjBackfill).filter(
                    PriceAdjBackfill.security_id == security_id, PriceAdjBackfill.source == SOURCE
                ).delete(synchronize_session=False)
                self.db.bulk_insert_mappings(
                    PriceAdjBackfill,
                    [
                        {
                            "security_id": security_id,
                            "source": SOURCE,
                            "price_date": day,
                            "adj_close": close,
                            "source_file_id": stored.id,
                            "fetched_at": now,
                        }
                        for day, close in closes
                    ],
                )
                run.rows_written += len(closes)
                expects = symbol in issuer.FUNDS
                company = self._company(symbol, fetch=True, run=run, now=now) if expects else None
                result = check(self.db, security_id, company, expects, now=now)
                outcomes.append(Outcome(symbol, len(closes), result))
                self.db.commit()
            joined = sum(1 for o in outcomes if o.check and o.check.joined)
            run.note = f"{len(names)} funds asked; {joined} joined"
        return outcomes

    def check_only(self, now: Optional[datetime] = None) -> List[Outcome]:
        """Work out every stored fund's checks again, fetching nothing."""
        now = now or datetime.now(timezone.utc)
        ids = [
            r[0]
            for r in self.db.query(PriceAdjBackfill.security_id)
            .filter(PriceAdjBackfill.source == SOURCE)
            .distinct()
        ]
        outcomes = []
        for security_id in ids:
            symbol = self.db.get(SecuritySymbol, security_id).symbol
            count = (
                self.db.query(PriceAdjBackfill)
                .filter(PriceAdjBackfill.security_id == security_id, PriceAdjBackfill.source == SOURCE)
                .count()
            )
            expects = symbol in issuer.FUNDS
            company = self._company(symbol, fetch=False, now=now) if expects else None
            outcomes.append(Outcome(symbol, count, check(self.db, security_id, company, expects, now=now)))
        self.db.commit()
        return sorted(outcomes, key=lambda o: o.symbol)
