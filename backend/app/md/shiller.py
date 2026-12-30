"""Robert Shiller's S&P data: monthly price, dividends, earnings and CAPE since 1871.

The file behind "Irrational Exuberance" (``ie_data.xls``), now published from
shillerdata.com; the old Yale copy stopped in October 2023. Its address changes
with each upload, so it is found from the page each time. It is kept in
``source_file`` before it is read.

Its figures go into the macro history as series of their own (``SERIES``, area
``valuation``), each value known from the day it was fetched: the latest months
are provisional (a month's price can be an early close, its CPI an estimate), and
when a later file changes one, that is a revision, kept like FRED's. Months are
written as decimals (2026.1 is October, 2026.11 November); a month with no figure
(dividends and earnings lag a quarter) is left out.

Run by hand or monthly (``md_shiller``); one page and one file a run.
"""
import gzip
import hashlib
import logging
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Callable, Dict, List, Optional
from urllib.parse import urljoin

from sqlalchemy.orm import Session

from app.md import sources
from app.md.closes import MARKET_ZONE
from app.md.jobs import tracked_run
from app.md.macro import apply
from app.md.models import MacroSeries, SourceFile

logger = logging.getLogger(__name__)

JOB = "md_shiller"
SOURCE = "shiller"
PAGE = "https://shillerdata.com/"

# code → (column in the Data sheet, name, units)
SERIES: Dict[str, tuple] = {
    "SHILLER_P": (1, "S&P Composite price (Shiller)", "Index, monthly average of daily closes"),
    "SHILLER_D": (2, "S&P Composite dividends (Shiller)", "Index points, 12 months to the month"),
    "SHILLER_E": (3, "S&P Composite earnings (Shiller)", "Index points, 12 months to the month"),
    "SHILLER_CPI": (4, "Consumer prices, as Shiller uses them", "Index"),
    "SHILLER_CAPE": (12, "Cyclically adjusted price/earnings ratio (CAPE)", "Ratio: price over 10 years' real earnings"),
}


def file_address(page: bytes) -> str:
    """The data file's address, from the page that links to it."""
    text = page.decode("utf-8", "replace")
    found = re.search(r'href="([^"]*ie_data\.xls[^"]*)"', text)
    if not found:
        raise ValueError("the page links to no ie_data.xls")
    return urljoin(PAGE, found.group(1).replace("&amp;", "&"))


def month(value) -> Optional[date]:
    """Shiller's decimal month: 1871.01 is January 1871, 2026.1 October 2026."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    year = int(number)
    month_number = int(round((number - year) * 100))
    if not 1 <= month_number <= 12:
        return None
    return date(year, month_number, 1)


def read(content: bytes) -> Dict[str, Dict[date, Decimal]]:
    """Each series' monthly values from the file's Data sheet."""
    import xlrd

    sheet = xlrd.open_workbook(file_contents=content).sheet_by_name("Data")
    out: Dict[str, Dict[date, Decimal]] = {code: {} for code in SERIES}
    for row in range(sheet.nrows):
        day = month(sheet.cell_value(row, 0))
        if day is None:
            continue
        for code, (column, _, _) in SERIES.items():
            if column >= sheet.ncols:
                continue
            try:
                value = Decimal(str(sheet.cell_value(row, column))).quantize(Decimal("0.000001"))
            except (InvalidOperation, ValueError):
                continue  # blank or "NA"
            out[code][day] = value
    return out


def run_shiller(db: Session, fetch: Optional[Callable[[str], bytes]] = None, now: Optional[datetime] = None) -> str:
    fetch = fetch or sources.fetch
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(MARKET_ZONE).date()  # New York's day: an evening run at 02:00 UTC is still the day before
    with tracked_run(db, JOB) as run:
        page = fetch(PAGE)
        run.requests += 1
        content = fetch(file_address(page))
        run.requests += 1
        values = read(content)
        months = len(values["SHILLER_P"])
        if months < 1000:
            # A file that looks wrong is reported and nothing changes (md's rule).
            run.outcome = "failed"
            run.note = f"the file holds only {months} months; not applied"
            return run.note
        stored = (
            db.query(SourceFile)
            .filter(SourceFile.source == SOURCE, SourceFile.name == "ie_data", SourceFile.as_of == today)
            .first()
        ) or SourceFile(source=SOURCE, name="ie_data", as_of=today)
        stored.content, stored.sha256 = gzip.compress(content), hashlib.sha256(content).hexdigest()
        stored.rows, stored.fetched_at = months, now
        db.add(stored)
        written = 0
        for code, (_, name, units) in SERIES.items():
            series = db.get(MacroSeries, code) or MacroSeries(code=code)
            series.source, series.area, series.name, series.units = SOURCE, "valuation", name, units
            series.frequency, series.seasonal = "M", None
            db.add(series)
            db.flush()
            rows: List = [(observed, today, None, value) for observed, value in values[code].items()]
            written += apply(db, code, rows, None)
            if values[code]:
                series.first_observed, series.last_observed = min(values[code]), max(values[code])
            series.revisions_through, series.fetched_at = today, now
        db.commit()
        run.rows_written = written
        run.note = f"{months} months; {written} values or revisions written"
        return run.note
