"""The fund company's own yearly returns, to check older fund closes against.

A fund's yearly total return at NAV, as its company publishes it:

- iShares: the fund's data download, whose Performance sheet gives each month's
  total (NAV) return from launch; twelve months chained make a calendar year.
- State Street (SPDR): the fund's daily NAV history and the one distributions
  file for every SPDR fund; each day's NAV plus that day's distributions over the
  day before's, chained. Its NAVs are not adjusted for splits, so a day whose NAV
  moves by a whole ratio while the shares outstanding move the other way is a split.

Fetched only when ``md-backfill`` runs, never on a schedule, and every file kept
in ``source_file``. For personal use only: the companies' terms allow personal,
non-commercial use and forbid reproduction, so none of it is shown outside the
household. Invesco (PICB, DBC) refuses scripts and Vanguard's (VNQ) figures are not
read, so those funds have no fund-company check.

The comparison (``compare``) is over the whole span both have, annualised: Yahoo
follows the market price and the company reports NAV, and in a crisis a fund
trades at a discount that unwinds a year later (bond funds in 2008-09), so a year
taken alone can differ by ten points with nothing wrong. A missing dividend never
unwinds, so it shows in the span.
"""
import gzip
import math
import re
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
from typing import Dict, List, Optional, Tuple

# Symbol → (company, the company's id for the fund).
FUNDS: Dict[str, Tuple[str, str]] = {
    "IWM": ("ishares", "239710"),
    "IWD": ("ishares", "239708"),
    "IWF": ("ishares", "239706"),
    "EFA": ("ishares", "239623"),
    "EEM": ("ishares", "239637"),
    "SHY": ("ishares", "239452"),
    "IEF": ("ishares", "239456"),
    "TLT": ("ishares", "239454"),
    "LQD": ("ishares", "239566"),
    "HYG": ("ishares", "239565"),
    "EMB": ("ishares", "239572"),
    "AGG": ("ishares", "239458"),
    "SPY": ("ssga", "spy"),
    "BWX": ("ssga", "bwx"),
    "BIL": ("ssga", "bil"),
    "GLD": ("ssga", "gld"),
}

ISHARES_URL = (
    "https://www.blackrock.com/varnish-api/blk-one01-product-data/product-data/api/v1/"
    "get-fund-document?appType=PRODUCT_PAGE&appSubType=ISHARES&targetSite=us-ishares"
    "&locale=en_US&portfolioId={id}&component=fundDownload&userType=individual"
)
SSGA_NAV_URL = (
    "https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-{id}.xlsx"
)
SSGA_DISTRIBUTIONS_URL = (
    "https://www.ssga.com/library-content/products/fund-data/etfs/us/"
    "spdr-etf-historical-distributions.xlsx"
)

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
)


def download(url: str) -> bytes:
    """A company file, asked for compressed: an iShares bond fund's download runs to
    tens of megabytes of XML (its holdings), which the server cuts off part-way."""
    request = urllib.request.Request(
        url, headers={"User-Agent": _USER_AGENT, "Accept-Encoding": "gzip"}
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        body = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
    return body


ISSUER_GAP = 0.0025  # annual return over the common span, 0.25 percentage point
DRIFT_LIMIT = 0.15  # the most the two may stand apart at a year end (a crisis discount)
MIN_YEARS = 3
# Webull's year is off when it is this much further from the company's than Yahoo's is.
WEBULL_OFF = 0.0025

Growth = Dict[int, float]  # calendar year → 1 + that year's total return


@dataclass
class IssuerResult:
    status: str  # agrees | differs | not_available
    years: int = 0
    gap: Optional[float] = None  # Yahoo less the company, annualised
    drift: Optional[float] = None  # the most they stood apart at a year end
    webull_off_years: List[int] = field(default_factory=list)
    note: str = ""


def _cells(row: str) -> List[str]:
    return [
        re.sub(r"<[^>]+>", "", cell).strip()
        for cell in re.findall(r"<ss:Cell[^>]*>(.*?)</ss:Cell>", row, re.S)
    ]


def ishares_yearly(content: bytes) -> Growth:
    """Calendar years from an iShares fund download's monthly NAV total returns.

    The download is Excel 2003 XML that standard XML readers refuse, so the
    Performance sheet is read by pattern. A year counts only with all twelve months.
    """
    text = content.decode("utf-8", "replace")
    start = text.find('ss:Name="Performance"')
    if start < 0:
        raise ValueError("no Performance sheet")
    end = text.find("<ss:Worksheet", start + 10)
    months: Dict[int, List[float]] = {}
    for row in re.findall(r"<ss:Row[^>]*>(.*?)</ss:Row>", text[start : end if end > 0 else None], re.S):
        cells = _cells(row)
        if len(cells) < 2 or not re.fullmatch(r"[A-Z][a-z]{2} \d{2}, \d{4}", cells[0]):
            continue
        try:
            value = float(cells[1].replace(",", "")) / 100
        except ValueError:
            continue  # "--" before the first full month
        months.setdefault(int(cells[0][-4:]), []).append(value)
    return {
        year: math.prod(1 + m for m in values)
        for year, values in months.items()
        if len(values) == 12
    }


def _number(value) -> float:
    text = str(value).strip() if value is not None else ""
    try:
        return float(text) if text else 0.0
    except ValueError:
        return 0.0


def ssga_distributions(content: bytes, ticker: str) -> Dict[date, float]:
    """Each ex-date's dividend and capital gains for one SPDR fund."""
    from openpyxl import load_workbook

    out: Dict[date, float] = {}
    sheet = load_workbook(BytesIO(content), read_only=True).worksheets[0]
    for row in sheet.iter_rows(values_only=True):
        if len(row) < 9 or str(row[1] or "").strip() != ticker.upper():
            continue
        try:
            day = datetime.strptime(str(row[3]).strip(), "%m/%d/%Y").date()
        except ValueError:
            continue
        out[day] = out.get(day, 0.0) + _number(row[6]) + _number(row[7]) + _number(row[8])
    return out


_RATIOS = (2, 3, 4, 5, 10, 1 / 2, 1 / 3, 1 / 4, 1 / 5, 1 / 10)


def ssga_yearly(nav_content: bytes, distributions: Dict[date, float]) -> Growth:
    """Calendar years from a SPDR fund's daily NAV and its distributions."""
    from openpyxl import load_workbook

    rows = []
    sheet = load_workbook(BytesIO(nav_content), read_only=True).worksheets[0]
    for row in sheet.iter_rows(values_only=True):
        try:
            day = datetime.strptime(str(row[0]), "%d-%b-%Y").date()
        except (ValueError, TypeError):
            continue
        if row[1]:
            rows.append((day, float(row[1]), _number(row[2])))
    rows.sort()
    if not rows:
        return {}
    # Growth at each year's last NAV, starting from 1.0 on the first day.
    growth, by_year = 1.0, {rows[0][0].year: 1.0}
    for (_, nav0, shares0), (day, nav1, shares1) in zip(rows, rows[1:]):
        factor = 1.0
        for ratio in _RATIOS:
            moved_shares = shares0 and shares1 and abs((shares1 / shares0) / ratio - 1) < 0.1
            if abs(nav1 / nav0 * ratio - 1) < 0.03 and moved_shares:
                factor = ratio  # a split: NAV and shares moved by the same whole ratio
                break
        growth *= (nav1 + distributions.get(day, 0.0)) * factor / nav0
        by_year[day.year] = growth
    return {year: by_year[year] / by_year[year - 1] for year in by_year if year - 1 in by_year}


def year_ends(closes: Dict[date, float]) -> Dict[int, float]:
    """Each calendar year's last close."""
    ends: Dict[int, Tuple[date, float]] = {}
    for day, close in closes.items():
        if day.year not in ends or day > ends[day.year][0]:
            ends[day.year] = (day, close)
    return {year: close for year, (_, close) in ends.items()}


def compare(company: Growth, yahoo: Dict[date, float], webull: Dict[date, float], this_year: int) -> IssuerResult:
    """Whether Yahoo's older closes agree with the company's, and which of
    Webull's years do not. Only ended years are compared."""
    y_end, w_end = year_ends(yahoo), year_ends(webull)
    years = sorted(y for y in company if y < this_year and y in y_end and y - 1 in y_end)
    if len(years) < MIN_YEARS:
        return IssuerResult("not_available", note=f"only {len(years)} years to compare with the company")
    first, last = years[0], years[-1]
    span = [y for y in range(first, last + 1)]
    if any(y not in company for y in span):
        return IssuerResult("not_available", note="the company's years have a gap")
    n = len(span)
    ours = (y_end[last] / y_end[first - 1]) ** (1 / n) - 1
    theirs = math.prod(company[y] for y in span) ** (1 / n) - 1
    drift = max(
        abs(math.log((y_end[y] / y_end[first - 1]) / math.prod(company[k] for k in range(first, y + 1))))
        for y in span
    )
    result = IssuerResult("agrees", years=n, gap=ours - theirs, drift=drift)
    if abs(result.gap) > ISSUER_GAP or drift > DRIFT_LIMIT:
        result.status = "differs"
        result.note = (
            f"Yahoo's {first}-{last} differs from the company's by {result.gap:+.2%} a year"
            f" (at most {drift:.1%} apart at a year end)"
        )
    for year in sorted(company):
        if year >= this_year or year not in w_end or year - 1 not in w_end:
            continue
        if year not in y_end or year - 1 not in y_end:
            continue
        theirs_year = company[year] - 1
        webull_off = abs(w_end[year] / w_end[year - 1] - 1 - theirs_year)
        yahoo_off = abs(y_end[year] / y_end[year - 1] - 1 - theirs_year)
        if webull_off - yahoo_off > WEBULL_OFF:
            result.webull_off_years.append(year)
    return result
