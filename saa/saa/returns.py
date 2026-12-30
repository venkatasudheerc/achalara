"""Expected returns: what each asset class might return a year over the next ten.

Each method reads only a run's frozen inputs and says how it works (``METHODS``).
A class gets only the methods that have inputs for it; one with none is left out
and the report says so. Nothing is made up to fill a gap.

The figures are nominal, total returns, a year: 0.05 is 5%.

Choices made here, each stated where it is used:
- the building block's valuation change assumes CAPE goes back to its median of
  the last 30 years over the ten years ahead;
- the equilibrium uses a risk aversion of 2.5, the usual value (He and Litterman),
  rather than one worked out from 2010-2026, whose unusually good years give about 10;
- the blend is the plain average of the methods that ran. Judging between them is
  left for later; the engine does no such judging yet.
"""
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from saa import risk
from saa.frame import Inputs

MIN_MONTHS = 120  # ten years of history before a historical estimate is made
REVERSION_YEARS = 30  # the CAPE median the valuation change returns to
HORIZON = 10
RISK_AVERSION = 2.5
GROWTH_YEARS = 40  # real earnings growth is measured over this many years

METHODS: Dict[str, str] = {
    "historical_premium": "the fund's past return over cash's, since both have prices (at least 10 years), "
    "plus today's 3-month Treasury yield",
    "yield": "the fund's own yield to maturity where its company gives one (its bonds' yields weighted by "
    "their share), else today's yield of bonds like its: Treasuries at its maturity, investment-grade "
    "corporates as the average of Moody's Aaa and Baa; a bond's yield is a strong guide to its next 10 "
    "years. Not net of defaults, so a corporate fund's (high yield above all) runs high, and an unhedged "
    "foreign fund's leaves out currency moves",
    "building_block": "Shiller's dividend yield, plus real earnings growth over the last 40 years (10-year "
    "average earnings, after inflation), plus 10-year breakeven inflation, plus CAPE going back to its "
    "median of the last 30 years over 10 years",
    "cape": "one over Shiller's CAPE (an earnings yield, after inflation), plus 10-year breakeven inflation",
    "equilibrium": "the returns that make the policy's benchmark the best mix (Black-Litterman's equilibrium): "
    "today's 3-month yield plus 2.5 times the covariance with the benchmark",
    "survey": "BlackRock's published expected return over 10 years for the asset that stands for the class "
    "(its capital market assumptions, fetched by hand before the run); a near match is said",
}

# Asset class code → (BlackRock's series, how close). Confirmed by the owner on 2026-12-28,
# near matches included and marked.
SURVEY: Dict[str, tuple] = {
    "us_large_cap": ("SURVEY_BLK_US_LARGE_CAP_EQUITIES", "match"),
    "us_small_cap": ("SURVEY_BLK_US_SMALL_CAP_EQUITIES", "match"),
    "intl_developed": ("SURVEY_BLK_GLOBAL_EX_US_LARGE_CAP_EQUITIES", "near: World ex-US, with Canada"),
    "emerging_markets": ("SURVEY_BLK_EMERGING_LARGE_CAP_EQUITIES", "match"),
    "intermediate_treasuries": ("SURVEY_BLK_US_GOVERNMENT_ALL_MATURITIES", "match: all maturities"),
    "long_treasuries": ("SURVEY_BLK_US_GOVERNMENT_10_YEARS", "match: 10 years and more"),
    "ig_corporates": ("SURVEY_BLK_US_CREDIT_ALL_MATURITIES", "match"),
    "hy_corporates": ("SURVEY_BLK_US_HIGH_YIELD", "match"),
    "intl_sovereigns": ("SURVEY_BLK_GLOBAL_EX_US_TREASURIES_HEDGED", "near: hedged, where BWX is not"),
    "em_debt": ("SURVEY_BLK_USD_EM_DEBT", "match"),
    "reits": ("SURVEY_BLK_LISTED_REITS", "near: developed-world REITs, not US only"),
    "cash": ("SURVEY_BLK_US_CASH", "match"),
}

# Asset class code → how its bond yield is read (FRED codes, averaged).
YIELDS: Dict[str, List[str]] = {
    "cash": ["DGS3MO"],
    "short_treasuries": ["DGS2"],  # 1-3 years
    "intermediate_treasuries": ["DGS5", "DGS10"],  # 7-10 years
    "long_treasuries": ["DGS30"],  # 20 years and more
    "ig_corporates": ["DAAA", "DBAA"],
}
SHILLER_CLASSES = ("us_large_cap",)


def _latest(inputs: Inputs, code: str) -> Optional[float]:
    series = inputs.macro_series(code)
    return float(series.iloc[-1]) if len(series) else None


def _percent(inputs: Inputs, code: str) -> Optional[float]:
    value = _latest(inputs, code)
    return None if value is None else value / 100


@dataclass
class Estimate:
    value: Optional[float]
    why: str = ""  # what it was worked out from, or why there is none


@dataclass
class ClassReturns:
    code: str
    name: str
    symbol: str
    estimates: Dict[str, Estimate] = field(default_factory=dict)

    @property
    def blend(self) -> Optional[float]:
        values = [e.value for e in self.estimates.values() if e.value is not None]
        return float(np.mean(values)) if values else None


class Methods:
    """The methods, over one run's inputs."""

    def __init__(self, inputs: Inputs):
        self.inputs = inputs
        self.cash_rate = _percent(inputs, "DGS3MO")
        self.inflation = _percent(inputs, "T10YIE")
        self.monthly = inputs.monthly
        self.cash = next((a.symbol for a in inputs.rules.assets if a.code == "cash"), None)

    def historical_premium(self, code: str, symbol: str) -> Estimate:
        if self.cash_rate is None:
            return Estimate(None, "no 3-month Treasury yield on file")
        if code == "cash":
            return Estimate(self.cash_rate, "the cash class is today's 3-month yield")
        both = self.monthly[[symbol, self.cash]].dropna()
        if len(both) < MIN_MONTHS:
            return Estimate(None, f"only {len(both)} months with cash's prices too")
        premium = risk.annual_return(both[symbol]) - risk.annual_return(both[self.cash])
        return Estimate(
            premium + self.cash_rate,
            f"{premium:+.2%} over cash, {both.index[0]:%Y-%m} to {both.index[-1]:%Y-%m}, plus {self.cash_rate:.2%}",
        )

    def bond_yield(self, code: str, symbol: str) -> Estimate:
        own = _percent(self.inputs, f"FUND_YTM_{symbol}")
        if own is not None:
            return Estimate(own, f"{symbol}'s own yield to maturity, {own:.2%}")
        codes = YIELDS.get(code)
        if not codes:
            return Estimate(None, "no yield on file for this class")
        values = [_percent(self.inputs, c) for c in codes]
        if any(v is None for v in values):
            return Estimate(None, f"no {', '.join(codes)} on file")
        return Estimate(float(np.mean(values)), " and ".join(f"{c} {v:.2%}" for c, v in zip(codes, values)))

    def _shiller(self) -> Optional[pd.DataFrame]:
        table = pd.concat(
            {c: self.inputs.macro_series(f"SHILLER_{c}") for c in ("P", "D", "E", "CPI", "CAPE")}, axis=1
        )
        return table if len(table.dropna(subset=["P", "D"])) else None

    def building_block(self, code: str, symbol: str) -> Estimate:
        if code not in SHILLER_CLASSES:
            return Estimate(None, "valuation data on file for US large cap only")
        table = self._shiller()
        if table is None or self.inflation is None:
            return Estimate(None, "no Shiller data or breakeven inflation on file")
        with_dividends = table.dropna(subset=["P", "D"])
        dividend_yield = float(with_dividends.D.iloc[-1] / with_dividends.P.iloc[-1])
        real_e = (table.E / table.CPI).dropna()
        ten_year = real_e.rolling(120).mean().dropna()
        then = ten_year[ten_year.index <= ten_year.index[-1] - pd.DateOffset(years=GROWTH_YEARS)]
        if then.empty:
            return Estimate(None, "not enough earnings history")
        growth = float((ten_year.iloc[-1] / then.iloc[-1]) ** (1 / GROWTH_YEARS) - 1)
        cape = table.CAPE.dropna()
        recent = cape[cape.index > cape.index[-1] - pd.DateOffset(years=REVERSION_YEARS)]
        median, now = float(recent.median()), float(cape.iloc[-1])
        valuation = (median / now) ** (1 / HORIZON) - 1
        total = dividend_yield + growth + self.inflation + valuation
        return Estimate(
            total,
            f"dividend yield {dividend_yield:.2%} + real earnings growth {growth:.2%} + inflation "
            f"{self.inflation:.2%} + CAPE {now:.1f} to {median:.1f} over {HORIZON} years {valuation:+.2%}",
        )

    def cape(self, code: str, symbol: str) -> Estimate:
        if code not in SHILLER_CLASSES:
            return Estimate(None, "CAPE on file for US large cap only")
        table = self._shiller()
        if table is None or self.inflation is None:
            return Estimate(None, "no Shiller data or breakeven inflation on file")
        now = float(table.CAPE.dropna().iloc[-1])
        return Estimate(1 / now + self.inflation, f"1 / CAPE {now:.1f} = {1 / now:.2%}, plus inflation {self.inflation:.2%}")

    def survey(self, code: str, symbol: str) -> Estimate:
        found = SURVEY.get(code)
        if not found:
            return Estimate(None, "no published forecast for this class")
        series, closeness = found
        value = _percent(self.inputs, series)
        if value is None:
            return Estimate(None, f"BlackRock's figures not fetched before this run ({series})")
        observed = self.inputs.macro_series(series).index[-1]
        return Estimate(value, f"BlackRock, data as of {observed:%Y-%m-%d} ({closeness})")

    def equilibrium_all(self) -> Dict[str, Estimate]:
        """Every fund's equilibrium return at once (they come from one covariance)."""
        symbols = self.inputs.rules.symbols
        months = self.inputs.common(symbols)
        if self.cash_rate is None or len(months) < MIN_MONTHS // 2:
            return {}
        sigma = risk.covariance(months)
        b = self.inputs.benchmark.reindex(sigma.columns).fillna(0.0)
        implied = self.cash_rate + RISK_AVERSION * (sigma @ b)
        why = f"from the benchmark over {months.index[0]:%Y-%m} to {months.index[-1]:%Y-%m}, risk aversion {RISK_AVERSION}"
        return {s: Estimate(float(v), why) for s, v in implied.items()}


def estimate(inputs: Inputs) -> List[ClassReturns]:
    """Every method for every asset class in the run's policy."""
    methods = Methods(inputs)
    equilibrium = methods.equilibrium_all()
    run: Dict[str, Callable] = {
        "historical_premium": methods.historical_premium,
        "yield": methods.bond_yield,
        "building_block": methods.building_block,
        "cape": methods.cape,
        "survey": methods.survey,
    }
    out = []
    for asset in inputs.rules.assets:
        found = ClassReturns(asset.code, asset.name, asset.symbol)
        for name, method in run.items():
            found.estimates[name] = method(asset.code, asset.symbol)
        found.estimates["equilibrium"] = equilibrium.get(asset.symbol, Estimate(None, "no covariance or cash rate"))
        out.append(found)
    return out


def lines(results: List[ClassReturns]) -> List[str]:
    names = list(METHODS)
    head = f"{'':28}" + "".join(f"{n[:12]:>13}" for n in names) + f"{'blend':>9}"
    out = [head]
    for r in results:
        cells = "".join(
            f"{r.estimates[n].value:>13.2%}" if r.estimates[n].value is not None else f"{'':>13}" for n in names
        )
        blend = f"{r.blend:>9.2%}" if r.blend is not None else f"{'':>9}"
        out.append(f"{r.name[:22] + ' ' + r.symbol:28}{cells}{blend}")
    out.append("")
    out.append("How each is worked out:")
    out += [f"  {n}: {d}" for n, d in METHODS.items()]
    out.append("  blend: the plain average of the methods that ran for that class.")
    return out
