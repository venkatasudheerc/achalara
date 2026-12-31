"""Macro series from FRED (the Federal Reserve Bank of St. Louis), with every revision.

The four areas the portfolio engine's macro reading scores: growth, inflation,
monetary policy and financial conditions. ``SERIES`` is the one list; add a
series there.

Each value is kept with the days it was known (``macro_value_hist``): a revised
figure is a new row from the day it was published. A series' first run reads
its whole history of revisions (FRED's real-time periods, as ALFRED keeps them);
each run after reads the revisions published since a week before the last run,
so running it again changes nothing. Every answer is kept in ``source_file``: a
series' first whole read for good, a nightly read for ``KEEP_ANSWERS_DAYS``.

FRED needs a key (``FRED_API_KEY``), sent in each request's address, so an
address is never logged. Without a key the job is skipped.
"""
import gzip
import hashlib
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.md.config import settings
from app.md.jobs import tracked_run
from app.md.closes import MARKET_ZONE
from app.md.models import MacroSeries, MacroValueHist, SourceFile
from app.utils.market_calendar import is_market_day

logger = logging.getLogger(__name__)

JOB = "md_macro_series"
SOURCE = "fred"
_HOST = "https://api.stlouisfed.org/fred/"
_FIRST = "1776-07-04"  # FRED's earliest real-time day: every revision
_OPEN = "9999-12-31"  # FRED's "still the latest"
PAGE = 100000  # FRED's most observations per answer
# FRED allows 2,000 vintage dates in one request's real-time period, and counts the one in
# force on its first day as well: windows step by fewer, to leave room.
VINTAGES = 1900
VINTAGE_PAGE = 10000  # FRED's most vintage dates in one answer
REREAD_DAYS = 7  # each run reads revisions again from a week before the last
# A nightly read's answers are kept this long; a series' first whole read is kept for good.
KEEP_ANSWERS_DAYS = 90
PACE_SECONDS = 0.6  # FRED allows 120 requests a minute; this stays near half


class Series(NamedTuple):
    code: str
    area: str


# Kept small on purpose: what the macro reading scores. Names, units and frequency
# come from FRED itself.
SERIES: List[Series] = [
    # Growth
    Series("GDPC1", "growth"),  # real GDP, quarterly
    Series("INDPRO", "growth"),  # industrial production
    Series("PAYEMS", "growth"),  # nonfarm payrolls
    Series("UNRATE", "growth"),  # unemployment rate
    Series("ICSA", "growth"),  # initial jobless claims, weekly
    Series("USREC", "growth"),  # NBER recession months (0 or 1)
    # Inflation
    Series("CPIAUCSL", "inflation"),  # consumer prices
    Series("CPILFESL", "inflation"),  # consumer prices less food and energy
    Series("PCEPILFE", "inflation"),  # core PCE prices, the Fed's measure
    Series("T5YIE", "inflation"),  # 5-year breakeven inflation, daily
    Series("T10YIE", "inflation"),  # 10-year breakeven inflation, daily
    # Monetary policy
    Series("DFF", "policy"),  # effective federal funds rate, daily
    Series("DGS3MO", "policy"),  # 3-month Treasury yield
    Series("DGS1", "policy"),  # 1-year Treasury yield
    Series("DGS2", "policy"),  # 2-year Treasury yield
    Series("DGS5", "policy"),  # 5-year Treasury yield
    Series("DGS10", "policy"),  # 10-year Treasury yield
    Series("DGS30", "policy"),  # 30-year Treasury yield
    Series("DFII10", "policy"),  # 10-year real yield (TIPS)
    Series("T10Y2Y", "policy"),  # 10-year less 2-year
    Series("T10Y3M", "policy"),  # 10-year less 3-month
    # Financial conditions
    Series("NFCI", "conditions"),  # Chicago Fed financial conditions, weekly
    Series("STLFSI4", "conditions"),  # St. Louis Fed financial stress, weekly
    Series("BAA10Y", "conditions"),  # Moody's Baa corporate less 10-year Treasury
    Series("DAAA", "conditions"),  # Moody's seasoned Aaa corporate yield
    Series("DBAA", "conditions"),  # Moody's seasoned Baa corporate yield
]


def _get(path: str, params: Dict[str, str]) -> dict:
    query = urllib.parse.urlencode({**params, "api_key": settings.fred_api_key, "file_type": "json"})
    request = urllib.request.Request(f"{_HOST}{path}?{query}", headers={"User-Agent": "achalara-md"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


# Replaced in tests; nothing in the test suite reaches the network.
Fetch = Callable[[str, Dict[str, str]], dict]
fetch: Fetch = _get


def _day(text: str) -> Optional[date]:
    return None if text == _OPEN else date.fromisoformat(text)


def _value(text: str) -> Optional[Decimal]:
    try:
        return Decimal(text).quantize(Decimal("0.000001"))
    except (InvalidOperation, ValueError):
        return None  # "." is FRED's "no value"


Row = Tuple[date, date, Optional[date], Decimal]  # observed, known from, known to, value


def apply(db: Session, code: str, rows: List[Row], since: Optional[date]) -> int:
    """Merge real-time rows into the series' history; the number of rows written.

    A row whose value is what was already known on its first day extends that
    row; a different value ends it the day before and starts a new one. Rows the
    source cuts at ``since`` (the start of the window asked for) are known from
    before then, so they only ever extend.
    """
    query = db.query(MacroValueHist).filter(MacroValueHist.code == code)
    if since is not None:
        query = query.filter((MacroValueHist.known_to.is_(None)) | (MacroValueHist.known_to >= since - timedelta(days=1)))
    held: Dict[date, List[MacroValueHist]] = defaultdict(list)
    for row in query:
        held[row.observed].append(row)
    written = 0
    for observed, known_from, known_to, value in sorted(rows):
        spans = sorted(held[observed], key=lambda r: r.known_from)
        covering = next(
            (
                r
                for r in reversed(spans)
                if r.known_from <= known_from and (r.known_to is None or r.known_to >= known_from - timedelta(days=1))
            ),
            None,
        )
        if covering is not None and covering.value == value:
            if covering.known_to is not None and (known_to is None or known_to > covering.known_to):
                covering.known_to = known_to
            continue
        if covering is not None:
            if covering.known_from == known_from:
                covering.value, covering.known_to = value, known_to  # the same day, corrected
                written += 1
                continue
            covering.known_to = known_from - timedelta(days=1)
        new = MacroValueHist(code=code, observed=observed, known_from=known_from, known_to=known_to, value=value)
        db.add(new)
        held[observed].append(new)
        written += 1
    db.flush()
    return written


@dataclass
class Outcome:
    code: str
    rows_read: int = 0
    rows_written: int = 0
    problem: Optional[str] = None


class MacroService:
    """Bring every listed series up to date."""

    def __init__(self, db: Session, fetch_with: Optional[Fetch] = None, sleep: Callable[[float], None] = time.sleep):
        self.db = db
        self._fetch = fetch_with or fetch
        self._sleep = sleep

    def _ask(self, path: str, params: Dict[str, str], run) -> dict:
        if run.requests:
            self._sleep(PACE_SECONDS)
        run.requests += 1
        return self._fetch(path, params)

    def _keep(self, code: str, since: Optional[date], answers: List[dict], rows: int, today: date, now: datetime) -> None:
        """Keep a run's answers for one series, named by where they start, so a whole
        history read is never replaced by a later, shorter read the same day."""
        code = f"{code} from {since.isoformat() if since else _FIRST}"
        content = json.dumps(answers, sort_keys=True).encode()
        stored = (
            self.db.query(SourceFile)
            .filter(SourceFile.source == SOURCE, SourceFile.name == code, SourceFile.as_of == today)
            .first()
        )
        if stored is None:
            stored = SourceFile(source=SOURCE, name=code, as_of=today)
            self.db.add(stored)
        stored.content = gzip.compress(content)
        stored.sha256 = hashlib.sha256(content).hexdigest()
        stored.rows = rows
        stored.fetched_at = now

    def _windows(self, code: str, since: Optional[date], run, answers: List[dict]) -> List[Tuple[str, str]]:
        """The real-time windows to ask for: each holds at most VINTAGES vintage dates
        (a daily series has one nearly every day), and ends the day before the next
        begins, so a value that carries across a boundary joins up again."""
        first = since.isoformat() if since else _FIRST
        # Always the whole list: FRED answers a server error to a window with no vintages,
        # as a week of a monthly series often is.
        dates: List[str] = []
        while True:
            answer = self._ask(
                "series/vintagedates",
                {
                    "series_id": code,
                    "realtime_start": _FIRST,
                    "realtime_end": _OPEN,
                    "limit": str(VINTAGE_PAGE),
                    "offset": str(len(dates)),
                },
                run,
            )
            answers.append(answer)
            page = answer.get("vintage_dates") or []
            dates += page
            if len(page) < VINTAGE_PAGE:
                break
        dates = [d for d in dates if d > first]
        if len(dates) <= VINTAGES:
            return [(first, _OPEN)]
        starts = [first] + [dates[i] for i in range(VINTAGES, len(dates), VINTAGES)]
        ends = [
            (date.fromisoformat(s) - timedelta(days=1)).isoformat() for s in starts[1:]
        ] + [_OPEN]
        return list(zip(starts, ends))

    def _one(self, entry: Series, run, today: date, now: datetime) -> Outcome:
        outcome = Outcome(entry.code)
        series = self.db.get(MacroSeries, entry.code)
        info = self._ask("series", {"series_id": entry.code}, run).get("seriess") or []
        if not info:
            outcome.problem = "FRED does not know this series"
            return outcome
        info = info[0]
        if series is None:
            series = MacroSeries(code=entry.code, source=SOURCE, area=entry.area, name=info.get("title") or entry.code)
            self.db.add(series)
        series.area, series.name = entry.area, (info.get("title") or entry.code)[:255]
        series.units = (info.get("units") or "")[:200] or None
        series.frequency = info.get("frequency_short")
        series.seasonal = info.get("seasonal_adjustment_short")
        since = None if series.revisions_through is None else series.revisions_through - timedelta(days=REREAD_DAYS)
        answers, rows = [], []
        for start, end in self._windows(entry.code, since, run, answers):
            offset = 0
            while True:
                answer = self._ask(
                    "series/observations",
                    {
                        "series_id": entry.code,
                        "realtime_start": start,
                        "realtime_end": end,
                        "limit": str(PAGE),
                        "offset": str(offset),
                    },
                    run,
                )
                answers.append(answer)
                observations = answer.get("observations") or []
                for o in observations:
                    value = _value(o.get("value", "."))
                    if value is None:
                        continue
                    rows.append(
                        (
                            date.fromisoformat(o["date"]),
                            date.fromisoformat(o["realtime_start"]),
                            _day(o["realtime_end"]),
                            value,
                        )
                    )
                offset += len(observations)
                if len(observations) < PAGE or offset >= int(answer.get("count") or 0):
                    break
        self._keep(entry.code, since, answers, len(rows), today, now)
        outcome.rows_read = len(rows)
        outcome.rows_written = apply(self.db, entry.code, rows, since)
        if rows:
            observed = [r[0] for r in rows]
            series.first_observed = min([d for d in (series.first_observed, min(observed)) if d])
            series.last_observed = max([d for d in (series.last_observed, max(observed)) if d])
        series.revisions_through, series.fetched_at = today, now
        return outcome

    def run(self, now: Optional[datetime] = None) -> str:
        now = now or datetime.now(timezone.utc)
        today = now.date()
        with tracked_run(self.db, JOB) as run:
            if not settings.fred_api_key:
                run.outcome = "skipped"
                run.note = "FRED_API_KEY is not set; no macro series fetched"
                return run.note
            outcomes = []
            for entry in SERIES:
                try:
                    # A savepoint per series: a failure undoes that series alone.
                    with self.db.begin_nested():
                        outcome = self._one(entry, run, today, now)
                    self.db.commit()
                    outcomes.append(outcome)
                except Exception as exc:  # noqa: BLE001
                    # Never the exception's text: an HTTP error could carry the address, and with it the key.
                    # The status code is safe to log; the address and the error's text are not.
                    kind = type(exc).__name__ + (f" {exc.code}" if isinstance(exc, urllib.error.HTTPError) else "")
                    logger.warning("Macro series %s could not be fetched (%s)", entry.code, kind)
                    outcomes.append(Outcome(entry.code, problem=f"could not be fetched ({kind})"))
            run.rows_written = sum(o.rows_written for o in outcomes)
            failed = [o.code for o in outcomes if o.problem]
            removed = self._forget_old_answers(today, [o.code for o in outcomes if not o.problem])
            run.note = (
                f"{len(outcomes) - len(failed)} of {len(outcomes)} series up to date; "
                f"{run.rows_written} values or revisions written"
                + (f"; not read: {', '.join(failed)}" if failed else "")
                + (f"; {removed} answers older than {KEEP_ANSWERS_DAYS} days removed" if removed else "")
            )
            return run.note

    def _forget_old_answers(self, today: date, read: List[str]) -> int:
        """Remove the nightly answers older than KEEP_ANSWERS_DAYS of the series read in this
        run. A daily series' week-long read holds its whole history (every date has a value
        valid that week), so kept for ever they would add hundreds of MB a year for a few new
        values a night. A series' first whole read (``from 1776-07-04``) is never removed:
        with it and the last 90 days a reader can be fixed and read again, and FRED can always
        be asked again. A series that failed keeps every file until it is read again."""
        if not read:
            return 0
        removed = (
            self.db.query(SourceFile)
            .filter(
                SourceFile.source == SOURCE,
                SourceFile.as_of < today - timedelta(days=KEEP_ANSWERS_DAYS),
                or_(*[SourceFile.name.like(f"{code} from %") for code in read]),
                SourceFile.name.notlike(f"% from {_FIRST}"),
            )
            .delete(synchronize_session=False)
        )
        self.db.commit()
        return removed


# Past this many market days with no successful read, a series is named on System status.
STALE_AFTER_MARKET_DAYS = 4


def _new_york_day(moment: datetime) -> date:
    if moment.tzinfo is None:  # SQLite hands timestamps back without a zone; they are UTC
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(MARKET_ZONE).date()


def _market_days_after(day: date, today: date) -> int:
    return sum(1 for k in range(1, (today - day).days + 1) if is_market_day(day + timedelta(days=k)))


def stale_series(db: Session, now: Optional[datetime] = None) -> List[Tuple[str, Optional[date]]]:
    """The series in SERIES not read for more than STALE_AFTER_MARKET_DAYS market days, as
    ``(code, the day last read or None)``. ``fetched_at`` changes only when a series is read in
    full, so a bad or missing key, or one series failing, shows here even though the job itself
    is recorded as having run. Nothing when no series has ever been read (not set up)."""
    now = now or datetime.now(timezone.utc)
    read = {
        code: fetched
        for code, fetched in db.query(MacroSeries.code, MacroSeries.fetched_at).filter(
            MacroSeries.source == SOURCE, MacroSeries.fetched_at.isnot(None)
        )
    }
    if not read:
        return []
    today = _new_york_day(now)
    out = []
    for entry in SERIES:
        fetched = read.get(entry.code)
        day = _new_york_day(fetched) if fetched else None
        if day is None or _market_days_after(day, today) > STALE_AFTER_MARKET_DAYS:
            out.append((entry.code, day))
    return out


def describe_stale_series(stale: List[Tuple[str, Optional[date]]]) -> Optional[str]:
    """One line for System status and its alert. No day count, so the text stays the same from
    one day to the next while the problem lasts."""
    if not stale:
        return None
    named = ", ".join(f"{code} (last read {day.isoformat()})" if day else f"{code} (never read)" for code, day in stale)
    return (
        f"Macro series from FRED not read for more than {STALE_AFTER_MARKET_DAYS} market days: {named}. "
        "Check FRED_API_KEY and the market-data worker's log."
    )


def run_macro_series(db: Session, fetch_with: Optional[Fetch] = None) -> str:
    return MacroService(db, fetch_with).run()
