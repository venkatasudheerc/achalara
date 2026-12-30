"""Today's figures from fund companies and a manager's forecasts, fetched by hand.

For the portfolio engine's return methods, before each run
(``python -m app.cli md-fund-figures``); never on a schedule. Each file is kept in
``source_file`` and its figures go into the macro history, each known from the day
it was fetched. For personal use only: the companies' terms allow personal,
non-commercial use and forbid reproduction.

- A bond fund's yield (``FUND_YTM_<fund>``, percent): for an iShares fund, the
  average of its bonds' yields to maturity weighted by their share of the fund,
  from its download's Holdings sheet; for a SPDR fund, the yield to maturity in
  State Street's product file. Observed on the day the figures describe.
- BlackRock's capital market assumptions (``SURVEY_BLK_<asset>``, percent): each
  US-dollar asset's expected return a year over 10 years, observed on the day its
  data is as of. Which of BlackRock's assets stands for which of the engine's
  classes is the engine's choice, not market data's.
"""
import gzip
import hashlib
import logging
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO
from typing import Callable, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.md import issuer
from app.md.closes import MARKET_ZONE
from app.md.jobs import tracked_run
from app.md.macro import apply
from app.md.models import MacroSeries, SourceFile

logger = logging.getLogger(__name__)

JOB = "md_fund_figures"
ISHARES_BOND_FUNDS = ("SHY", "IEF", "TLT", "LQD", "HYG", "EMB", "AGG")
SSGA_BOND_FUNDS = ("BWX",)
SSGA_PRODUCT_URL = "https://www.ssga.com/library-content/products/fund-data/etfs/us/spdr-product-data-us-en.xlsx"
BLACKROCK_URL = (
    "https://www.blackrock.com/blk-inst-c-assets/images/tools/blackrock-investment-institute/cma/"
    "blackrock-capital-market-assumptions.xlsx"
)
BLACKROCK_HORIZON = "10 year"


def _cells(row: str) -> List[str]:
    return [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<ss:Cell[^>]*>(.*?)</ss:Cell>", row, re.S)]


def ishares_yield(content: bytes) -> Tuple[date, Decimal]:
    """An iShares bond fund's yield to maturity, weighted by its bonds' share of the
    fund, and the day its holdings are as of."""
    text = content.decode("utf-8", "replace")
    start = text.find('ss:Name="Holdings"')
    if start < 0:
        raise ValueError("no Holdings sheet")
    end = text.find("<ss:Worksheet", start + 10)
    header, as_of, weighted, weight = None, None, 0.0, 0.0
    for row in re.findall(r"<ss:Row[^>]*>(.*?)</ss:Row>", text[start : end if end > 0 else None], re.S):
        cells = _cells(row)
        if len(cells) >= 2 and cells[0] == "Fund Holdings as of":
            as_of = datetime.strptime(cells[1], "%b %d, %Y").date()
        if "YTM (%)" in cells and "Weight (%)" in cells:
            header = cells
            continue
        if header is None or len(cells) != len(header):
            continue
        fields = dict(zip(header, cells))
        if fields.get("Asset Class") != "Fixed Income":
            continue  # cash and derivatives
        try:
            w, y = float(fields["Weight (%)"]), float(fields["YTM (%)"])
        except ValueError:
            continue
        weighted, weight = weighted + w * y, weight + w
    if as_of is None or weight < 90:
        raise ValueError(f"holdings cover {weight:.0f}% of the fund; not read")
    return as_of, Decimal(f"{weighted / weight:.6f}")


def _percent(text) -> Optional[Decimal]:
    found = re.search(r"-?\d+(\.\d+)?", str(text or ""))
    return Decimal(found.group(0)) if found and "%" in str(text) else None


def ssga_yields(content: bytes, tickers) -> Dict[str, Tuple[date, Decimal]]:
    """Each named SPDR fund's yield to maturity from State Street's product file."""
    from openpyxl import load_workbook

    rows = list(load_workbook(BytesIO(content), read_only=True).worksheets[0].iter_rows(values_only=True))
    header_at = next(i for i, r in enumerate(rows[:10]) if r and "Ticker" in [str(v).strip() for v in r if v])
    header = [str(v).strip() if v is not None else "" for v in rows[header_at]]
    ticker, ytm, as_of = header.index("Ticker"), header.index("Yield to Maturity"), header.index("As of**")
    out = {}
    for row in rows[header_at + 1 :]:
        if row and str(row[ticker] or "").strip() in tickers:
            value = _percent(row[ytm])
            if value is not None:
                out[str(row[ticker]).strip()] = (datetime.strptime(str(row[as_of]).strip(), "%b %d %Y").date(), value)
    return out


def _slug(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", text.upper()).strip("_")


def blackrock_returns(content: bytes) -> Tuple[date, Dict[str, Tuple[str, Decimal]]]:
    """BlackRock's US-dollar assets' expected returns over 10 years (percent), and the
    day the data is as of: code → (asset's name, value)."""
    from openpyxl import load_workbook

    rows = list(load_workbook(BytesIO(content), read_only=True, data_only=True).worksheets[0].iter_rows(values_only=True))
    found = next((re.search(r"data as of (\d{1,2} \w+ \d{4})", str(v)) for r in rows[:4] for v in r if v and "data as of" in str(v)), None)
    if not found:
        raise ValueError("no 'data as of' day in the file")
    as_of = datetime.strptime(found.group(1), "%d %B %Y").date()
    header = next(r for r in rows[:6] if r and "Asset" in r)
    column = list(header).index(BLACKROCK_HORIZON)
    out = {}
    for row in rows:
        if row and row[0] == "USD" and row[2] and isinstance(row[column], float):
            out[f"SURVEY_BLK_{_slug(row[2])}"[:60]] = (str(row[2]).strip(), Decimal(f"{row[column] * 100:.6f}"))
    return as_of, out


class FundFigures:
    def __init__(self, db: Session, fetch: Optional[Callable[[str], bytes]] = None):
        self.db = db
        self._fetch = fetch or issuer.download

    def _keep(self, source: str, name: str, content: bytes, today: date, now: datetime) -> None:
        stored = (
            self.db.query(SourceFile)
            .filter(SourceFile.source == source, SourceFile.name == name, SourceFile.as_of == today)
            .first()
        ) or SourceFile(source=source, name=name, as_of=today)
        stored.content, stored.sha256 = gzip.compress(content), hashlib.sha256(content).hexdigest()
        stored.rows, stored.fetched_at = 0, now
        self.db.add(stored)

    def _store(self, code: str, source: str, name: str, area: str, observed: date, value: Decimal, today: date, now: datetime) -> int:
        series = self.db.get(MacroSeries, code) or MacroSeries(code=code)
        series.source, series.area, series.name = source, area, name[:255]
        series.units, series.frequency = "Percent", None
        self.db.add(series)
        self.db.flush()
        written = apply(self.db, code, [(observed, today, None, value)], None)
        series.first_observed = min(d for d in (series.first_observed, observed) if d)
        series.last_observed = max(d for d in (series.last_observed, observed) if d)
        series.revisions_through, series.fetched_at = today, now
        return written

    def run(self, now: Optional[datetime] = None) -> List[str]:
        now = now or datetime.now(timezone.utc)
        today = now.astimezone(MARKET_ZONE).date()  # New York's day: an evening run at 02:00 UTC is still the day before
        lines: List[str] = []
        with tracked_run(self.db, JOB) as run:
            written = 0
            for fund in ISHARES_BOND_FUNDS:
                try:
                    content = self._fetch(issuer.ISHARES_URL.format(id=issuer.FUNDS[fund][1]))
                    run.requests += 1
                    self._keep("ishares_returns", fund, content, today, now)
                    as_of, value = ishares_yield(content)
                    written += self._store(f"FUND_YTM_{fund}", "ishares", f"{fund} yield to maturity (iShares)", "valuation", as_of, value, today, now)
                    lines.append(f"{fund}: yield {value:.2f}% on {as_of}")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("%s's figures could not be read: %s", fund, exc)
                    lines.append(f"{fund}: not read ({type(exc).__name__})")
            try:
                content = self._fetch(SSGA_PRODUCT_URL)
                run.requests += 1
                self._keep("ssga_product", "SPDR", content, today, now)
                for fund, (as_of, value) in ssga_yields(content, SSGA_BOND_FUNDS).items():
                    written += self._store(f"FUND_YTM_{fund}", "ssga", f"{fund} yield to maturity (State Street)", "valuation", as_of, value, today, now)
                    lines.append(f"{fund}: yield {value:.2f}% on {as_of}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("State Street's product file could not be read: %s", exc)
                lines.append(f"State Street: not read ({type(exc).__name__})")
            try:
                content = self._fetch(BLACKROCK_URL)
                run.requests += 1
                self._keep("blackrock_cma", "CMA", content, today, now)
                as_of, assets = blackrock_returns(content)
                for code, (name, value) in assets.items():
                    written += self._store(code, "blackrock", f"{name}: expected return over 10 years (BlackRock)", "survey", as_of, value, today, now)
                lines.append(f"BlackRock: {len(assets)} US-dollar assets, data as of {as_of}")
            except Exception as exc:  # noqa: BLE001
                logger.warning("BlackRock's file could not be read: %s", exc)
                lines.append(f"BlackRock: not read ({type(exc).__name__})")
            self.db.commit()
            run.rows_written = written
            run.note = "; ".join(lines)[:2000]
        return lines
