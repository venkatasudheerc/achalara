"""How the main asset classes have moved together: each class's fund's monthly
total returns, their correlations, and stocks against Treasuries over time.

Research reads this, so it describes the past and works no portfolio out. The
classes are the 18 of the paper's policy (Ang, Azimbayev and Kim, 2026) and the
Nasdaq-100, each held through one tracked fund; the list here is for display and stands apart
from the portfolio engine (``saa/``), which keeps its own.

Prices are Webull's adjusted closes and, for a fund whose checks passed
(``price_adj_backfill_check.joined``), the older closes from another source
before them, scaled to meet Webull's on its first day: the history the view
``md.security_close`` gives the engine, joined the same way here in Python so
the tests can run it.
"""
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from sqlalchemy.orm import Session

from app.md.models import PriceAdjBackfill, PriceAdjBackfillCheck, PriceAdjDaily
from app.md import performance as perf
from app.utils.returns import Close, period_returns

Month = Tuple[int, int]


@dataclass(frozen=True)
class AssetClass:
    symbol: str
    label: str
    family: str  # stocks, bonds, real_assets, cash


ASSET_CLASSES: Tuple[AssetClass, ...] = (
    AssetClass("SPY", "US large cap", "stocks"),
    AssetClass("IWM", "US small cap", "stocks"),
    AssetClass("IWD", "US value", "stocks"),
    AssetClass("IWF", "US growth", "stocks"),
    AssetClass("QQQ", "Nasdaq-100", "stocks"),
    AssetClass("EFA", "International developed", "stocks"),
    AssetClass("EEM", "Emerging markets", "stocks"),
    AssetClass("SHY", "Short-term Treasuries", "bonds"),
    AssetClass("IEF", "Intermediate Treasuries", "bonds"),
    AssetClass("TLT", "Long-term Treasuries", "bonds"),
    AssetClass("LQD", "Investment-grade corporates", "bonds"),
    AssetClass("HYG", "High-yield corporates", "bonds"),
    AssetClass("BWX", "International government bonds", "bonds"),
    AssetClass("PICB", "International corporates", "bonds"),
    AssetClass("EMB", "Emerging-market bonds", "bonds"),
    AssetClass("VNQ", "Real estate (REITs)", "real_assets"),
    AssetClass("GLD", "Gold", "real_assets"),
    AssetClass("DBC", "Commodities", "real_assets"),
    AssetClass("BIL", "Treasury bills (cash)", "cash"),
)

FAMILIES = {"stocks": "Stocks", "bonds": "Bonds", "real_assets": "Real assets", "cash": "Cash"}

PERIODS = ("all", "3y")
RECENT_MONTHS = 36
ROLLING_MONTHS = 36
STOCKS, TREASURIES = "SPY", "TLT"

NOTES = [
    "Monthly total returns (dividends and interest included), from each class's fund: the fund "
    "stands in for the class.",
    "Correlation runs from -1 (moved opposite) through 0 (unrelated) to +1 (moved together), "
    "measured over the months shown.",
    "Before Webull's five years, a fund's older closes come from Yahoo, used only where they agreed "
    "with Webull's and the fund company's figures.",
    "It describes how the classes have moved; correlations change, and it is not a forecast or advice.",
]


def _closes(db: Session, security_id: str) -> List[Close]:
    """Webull's adjusted closes, preceded by the joined older closes scaled to meet them."""
    webull = [
        (d, float(c))
        for d, c in db.query(PriceAdjDaily.price_date, PriceAdjDaily.adj_close)
        .filter(PriceAdjDaily.security_id == security_id)
        .order_by(PriceAdjDaily.price_date)
    ]
    if not webull:
        return []
    check = (
        db.query(PriceAdjBackfillCheck)
        .filter(PriceAdjBackfillCheck.security_id == security_id, PriceAdjBackfillCheck.joined.is_(True))
        .first()
    )
    if check is None:
        return webull
    first_day, first_close = webull[0]
    older = dict(
        db.query(PriceAdjBackfill.price_date, PriceAdjBackfill.adj_close).filter(
            PriceAdjBackfill.security_id == security_id,
            PriceAdjBackfill.source == check.source,
            PriceAdjBackfill.price_date <= first_day,
        )
    )
    meet = older.get(first_day)
    if not meet:  # no close on the day the two meet: the view joins nothing either
        return webull
    factor = first_close / float(meet)
    return sorted((d, float(c) * factor) for d, c in older.items() if d < first_day) + webull


def _monthly(db: Session, symbol: str, today: date) -> Dict[Month, float]:
    security_id = perf._security_id(db, symbol)
    if security_id is None:
        return {}
    return {
        r.key: r.ret
        for r in period_returns(_closes(db, security_id), "month", as_of=today)
        if not r.partial
    }


def _month_label(key: Month) -> str:
    return f"{key[0]:04d}-{key[1]:02d}"


def _corr(a: Sequence[float], b: Sequence[float]) -> Optional[float]:
    if len(a) < 3 or np.std(a) == 0 or np.std(b) == 0:
        return None
    return round(float(np.corrcoef(a, b)[0, 1]), 4)


def correlations(db: Session, period: str = "all", today: Optional[date] = None) -> Dict:
    """The classes' correlations over the months every class has (``all``), or the
    last three years of them (``3y``), with each class's yearly return and volatility."""
    if period not in PERIODS:
        raise ValueError(f"period must be one of {', '.join(PERIODS)}")
    today = today or date.today()
    monthly = {c.symbol: _monthly(db, c.symbol, today) for c in ASSET_CLASSES}
    shown = [c for c in ASSET_CLASSES if monthly[c.symbol]]
    missing = [c.symbol for c in ASSET_CLASSES if not monthly[c.symbol]]
    months = sorted(set.intersection(*(set(monthly[c.symbol]) for c in shown))) if shown else []
    if period == "3y":
        months = months[-RECENT_MONTHS:]
    if len(months) < 12:
        raise perf.UnknownSubject("Fewer than 12 months that every asset class's fund has on file")
    table = np.array([[monthly[c.symbol][m] for m in months] for c in shown])
    matrix = np.corrcoef(table)
    years = len(months) / 12
    classes = []
    for c, row in zip(shown, table):
        growth = float(np.prod(1 + row))
        classes.append(
            {
                "symbol": c.symbol,
                "label": c.label,
                "family": c.family,
                "annual_return": round(growth ** (1 / years) - 1, 6),
                "volatility": round(float(np.std(row, ddof=1)) * 12 ** 0.5, 6),
                "first_month": _month_label(min(monthly[c.symbol])),
            }
        )
    index = {c.symbol: k for k, c in enumerate(shown)}
    families = list(dict.fromkeys(c.family for c in shown))
    pairs = []
    for i, fa in enumerate(families):
        for fb in families[i:]:
            a_side = [index[c.symbol] for c in shown if c.family == fa]
            b_side = [index[c.symbol] for c in shown if c.family == fb]
            # Within one family, each pair once; across two, every pair.
            values = [matrix[x, y] for x in a_side for y in b_side if (x < y if fa == fb else True)]
            values = [v for v in values if not np.isnan(v)]
            if values:
                pairs.append({"a": fa, "b": fb, "average": round(float(np.mean(values)), 4)})
    notes = list(NOTES)
    if missing:
        notes.append(f"Not on file, so left out: {', '.join(missing)}.")
    return {
        "period": period,
        "first_month": _month_label(months[0]),
        "last_month": _month_label(months[-1]),
        "months": len(months),
        "basis": "total",
        "families": [{"family": f, "label": FAMILIES[f]} for f in families],
        "classes": classes,
        "matrix": [[None if np.isnan(v) else round(float(v), 4) for v in row] for row in matrix],
        "between": pairs,
        "notes": notes,
    }


def stocks_and_treasuries(db: Session, today: Optional[date] = None) -> Dict:
    """US stocks (SPY) against long-term Treasuries (TLT): the correlation of their
    monthly returns over each rolling 36 months, as each month ended."""
    today = today or date.today()
    stocks, bonds = _monthly(db, STOCKS, today), _monthly(db, TREASURIES, today)
    months = sorted(set(stocks) & set(bonds))
    if len(months) < ROLLING_MONTHS:
        raise perf.UnknownSubject(f"Fewer than {ROLLING_MONTHS} months of both {STOCKS} and {TREASURIES}")
    points = []
    for end in range(ROLLING_MONTHS, len(months) + 1):
        window = months[end - ROLLING_MONTHS : end]
        points.append(
            {
                "month": _month_label(window[-1]),
                "correlation": _corr([stocks[m] for m in window], [bonds[m] for m in window]),
            }
        )
    return {
        "stocks": STOCKS,
        "treasuries": TREASURIES,
        "window_months": ROLLING_MONTHS,
        "basis": "total",
        "points": points,
        "notes": [
            f"Each point is the correlation of {STOCKS}'s and {TREASURIES}'s monthly total returns over the "
            f"{ROLLING_MONTHS} months ending that month.",
            "Below 0, Treasuries tended to rise when stocks fell; above 0, the two tended to fall together.",
            NOTES[2],
            "It describes the past; it is not a forecast or advice.",
        ],
    }
