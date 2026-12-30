"""The macro scores: where the economy stands, by rules in code, from a run's frozen
macro values (only what was published by its known-by day).

Four areas, as the paper's macro reading: growth, inflation, monetary policy and
financial conditions. Each indicator is one rule in ``RULES``: a figure worked out
from one or two series, compared with two thresholds, giving a signal:

- growth: +1 strong, -1 weak;
- inflation: +1 hot, -1 cool;
- monetary policy: +1 tight, -1 easy;
- financial conditions: +1 stressed (tight), -1 loose.

An area's score is the average of its indicators' signals. The rules and their
thresholds are judgment, proposed for the owner's review; the macro agent reads
the scores and names the regime, and computes nothing itself.
"""
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from saa.frame import Inputs

AREAS = ("growth", "inflation", "policy", "conditions")

# The version of the rules below. A change of any rule is a new version, decided by the owner and
# recorded in smriti/decisions; past days are scored again under it and kept beside the old version's.
RULES_VERSION = 2
RULES_VERSIONS: Dict[int, Tuple[str, str]] = {
    1: ("2026-12-28", "the rules as first approved"),
    2: ("2026-12-30", "the Chicago Fed index read against its own 10-year norm"),
}


@dataclass
class Figure:
    value: float
    observed: date  # the period it describes
    said: str  # how it was worked out, in words


@dataclass(frozen=True)
class Rule:
    code: str
    area: str
    describes: str
    figure: Callable[["Series"], Optional[Figure]]
    plus_at: Optional[float]  # +1 from here on (None: never +1)
    minus_at: Optional[float]  # -1 from here on (None: never -1)
    unit: str  # pct, pp, k, index
    up: bool = True  # +1 on the high side (False: +1 on the low side, as for unemployment)

    def signal(self, value: float) -> int:
        """+1 once the value is past plus_at on its side, -1 once past minus_at on the
        other; 0 between them."""
        if self.plus_at is not None and (value >= self.plus_at if self.up else value <= self.plus_at):
            return 1
        if self.minus_at is not None and (value <= self.minus_at if self.up else value >= self.minus_at):
            return -1
        return 0

    @property
    def said(self) -> str:
        high, low = ("at or above", "at or below") if self.up else ("at or below", "at or above")
        plus = "never" if self.plus_at is None else f"{high} {self.plus_at}"
        minus = "never" if self.minus_at is None else f"{low} {self.minus_at}"
        return f"+1 {plus}; -1 {minus}; else 0"


@dataclass
class Signal:
    rule: Rule
    figure: Optional[Figure]
    signal: Optional[int]  # -1, 0, +1; None when the figure cannot be had

    def as_dict(self) -> Dict:
        r, f = self.rule, self.figure
        return {
            "indicator": r.code,
            "describes": r.describes,
            "value": None if f is None else round(f.value, 4),
            "unit": r.unit,
            "observed": None if f is None else f.observed.isoformat(),
            "how": None if f is None else f.said,
            "signal": self.signal,
            "rule": r.said,
            "plus_at": r.plus_at,
            "minus_at": r.minus_at,
            "up": r.up,
        }


@dataclass
class Scores:
    known_by: date
    signals: List[Signal] = field(default_factory=list)
    facts: Dict[str, object] = field(default_factory=dict)

    def area(self, name: str) -> Optional[float]:
        values = [s.signal for s in self.signals if s.rule.area == name and s.signal is not None]
        return round(sum(values) / len(values), 3) if values else None

    def as_dict(self) -> Dict:
        return {
            "known_by": self.known_by.isoformat(),
            "areas": {
                name: {
                    "score": self.area(name),
                    "word": word(name, self.area(name)),
                    "indicators": [s.as_dict() for s in self.signals if s.rule.area == name],
                }
                for name in AREAS
            },
            "facts": self.facts,
        }


class Series:
    """Macro series by code (value by period observed), from a run's frozen values or
    from market data as known on a day: anything with ``macro_series(code)``."""

    def __init__(self, source):
        self.source = source
        self._cache: Dict[str, pd.Series] = {}

    def __getitem__(self, code: str) -> pd.Series:
        if code not in self._cache:
            self._cache[code] = self.source.macro_series(code).dropna()
        return self._cache[code]

    def latest(self, code: str) -> Optional[Tuple[date, float]]:
        s = self[code]
        return (s.index[-1].date(), float(s.iloc[-1])) if len(s) else None

    def calendar(self, code: str, freq: str) -> pd.Series:
        """The series on its own calendar (``MS`` months, ``QS`` quarters, ``7D`` weeks), a period
        never published left empty: counting rows would compare with the wrong period whenever one
        is missing (the CPI has no October 2025)."""
        s = self[code]
        if not len(s):
            return s
        return s.reindex(pd.date_range(s.index[0], s.index[-1], freq=freq))

    def change(self, code: str, freq: str) -> Optional[Tuple[date, float]]:
        """Growth over a year, in percent: the latest period against the same period a year
        before, by date. None when that period was never published: nothing is estimated."""
        s = self.calendar(code, freq)
        if not len(s):
            return None
        latest = s.index[-1]
        before = s.get(latest - pd.DateOffset(years=1))
        if before is None or pd.isna(before):
            return None
        return latest.date(), (float(s.iloc[-1]) / float(before) - 1) * 100

    def ago(self, code: str, days: int) -> Optional[float]:
        """The value on the last observation at least ``days`` before the latest."""
        s = self[code]
        if not len(s):
            return None
        before = s[s.index <= s.index[-1] - pd.Timedelta(days=days)]
        return float(before.iloc[-1]) if len(before) else None


def _yoy(code: str, freq: str, name: str):
    def figure(series: Series) -> Optional[Figure]:
        found = series.change(code, freq)
        return None if found is None else Figure(found[1], found[0], f"{name}, change over a year ({code})")

    return figure


def _level(code: str, name: str):
    def figure(series: Series) -> Optional[Figure]:
        found = series.latest(code)
        return None if found is None else Figure(found[1], found[0], f"{name}, latest ({code})")

    return figure


def _payrolls(series: Series) -> Optional[Figure]:
    s = series.calendar("PAYEMS", "MS")
    if len(s) < 4 or pd.isna(s.iloc[-4]):  # the month three before, by date
        return None
    change = float(s.iloc[-1] - s.iloc[-4]) / 3
    return Figure(change, s.index[-1].date(), "nonfarm payrolls, average monthly change over 3 months, thousands (PAYEMS)")


def _unemployment_rise(series: Series) -> Optional[Figure]:
    """Sahm's rule: the 3-month average jobless rate less its low of the 12 months before."""
    s = series.calendar("UNRATE", "MS")
    if len(s) < 15:
        return None
    avg = s.rolling(3).mean()  # empty where any of its three calendar months is missing
    low = avg.iloc[-13:-1].min()  # among the averages that have all three months
    if pd.isna(avg.iloc[-1]) or pd.isna(low):
        return None
    rise = float(avg.iloc[-1] - low)
    return Figure(rise, s.index[-1].date(), "unemployment, 3-month average less its low of the year before, points (UNRATE)")


def _claims(series: Series) -> Optional[Figure]:
    s = series.calendar("ICSA", "7D")
    if len(s) < 56:
        return None
    four = s.rolling(4).mean()  # empty where any of its four weeks is missing
    low = four.iloc[-52:].min()
    if pd.isna(four.iloc[-1]) or pd.isna(low):
        return None
    low = float(low)
    return Figure((float(four.iloc[-1]) / low - 1) * 100, s.index[-1].date(), "jobless claims, 4-week average above its low of the last year, percent (ICSA)")


def _real_policy_rate(series: Series) -> Optional[Figure]:
    funds, core = series.latest("DFF"), series.change("PCEPILFE", "MS")
    if funds is None or core is None:
        return None
    return Figure(funds[1] - core[1], funds[0], f"fed funds {funds[1]:.2f}% less core PCE inflation {core[1]:.2f}%, points")


def _spread(series: Series, code: str, name: str) -> Optional[Figure]:
    found = series.latest(code)
    return None if found is None else Figure(found[1], found[0], f"{name}, points ({code})")


# Version 2 (2026-12-30): the Chicago Fed index against its 10-year median, in a spread one crisis
# does not dominate (the interquartile range / 1.349), with ten years of weekly readings needed.
NFCI_WEEKS = 520
IQR_TO_SIGMA = 1.349


def _nfci_against_norm(series: Series) -> Optional[Figure]:
    s = series["NFCI"]
    if not len(s):
        return None
    ten = s[s.index > s.index[-1] - pd.Timedelta(days=3652)]
    if len(ten) < NFCI_WEEKS:
        return None
    q1, q3 = np.percentile(ten.values, [25, 75])
    spread = (q3 - q1) / IQR_TO_SIGMA
    if spread <= 0:  # every reading alike: no scale to read the gap in, so no signal
        return None
    gap = float(s.iloc[-1] - ten.median())
    return Figure(gap / spread, s.index[-1].date(),
                  "Chicago Fed NFCI against its 10-year median, in its 10-year interquartile range / 1.349 (NFCI)")


def _funds_change(series: Series) -> Optional[Figure]:
    now, before = series.latest("DFF"), series.ago("DFF", 182)
    if now is None or before is None:
        return None
    return Figure(now[1] - before, now[0], "fed funds rate, change over 6 months, points (DFF)")


def _credit_spread(series: Series) -> Optional[Figure]:
    s = series["BAA10Y"]
    if len(s) < 2500:
        return None
    ten_years = s[s.index > s.index[-1] - pd.Timedelta(days=3652)]
    return Figure(float(s.iloc[-1] - ten_years.median()), s.index[-1].date(), "Moody's Baa less 10-year Treasury, against its 10-year median, points (BAA10Y)")


RULES: List[Rule] = [
    # growth: +1 strong, -1 weak
    Rule("real_gdp", "growth", "real GDP growth over a year", _yoy("GDPC1", "QS", "real GDP"), 2.5, 1.0, "pct"),
    Rule("payrolls", "growth", "jobs added a month, last 3 months", _payrolls, 150, 50, "k"),
    Rule("unemployment_rise", "growth", "rise in unemployment from its low (Sahm's rule)", _unemployment_rise, 0.1, 0.5, "pp", up=False),
    Rule("jobless_claims", "growth", "jobless claims above their low of the year", _claims, 5, 20, "pct", up=False),
    Rule("industrial_production", "growth", "industrial production over a year", _yoy("INDPRO", "MS", "industrial production"), 2.0, 0.0, "pct"),
    # inflation: +1 hot, -1 cool
    Rule("core_pce", "inflation", "core PCE inflation over a year (the Fed's measure)", _yoy("PCEPILFE", "MS", "core PCE prices"), 3.0, 2.0, "pct"),
    Rule("cpi", "inflation", "CPI inflation over a year", _yoy("CPIAUCSL", "MS", "consumer prices"), 3.5, 2.0, "pct"),
    Rule("breakeven_10y", "inflation", "10-year breakeven inflation", _level("T10YIE", "10-year breakeven"), 2.6, 1.8, "pct"),
    # monetary policy: +1 tight, -1 easy
    Rule("real_policy_rate", "policy", "fed funds less core inflation", _real_policy_rate, 1.5, 0.0, "pp"),
    Rule("funds_change", "policy", "fed funds change over 6 months", _funds_change, 0.5, -0.5, "pp"),
    Rule("curve_10y_3m", "policy", "10-year less 3-month yield (inverted reads as tight)", lambda s: _spread(s, "T10Y3M", "10-year less 3-month"), 0.0, None, "pp", up=False),
    # financial conditions: +1 stressed, -1 loose
    Rule("financial_conditions", "conditions", "Chicago Fed financial conditions against its 10-year norm", _nfci_against_norm, 1.25, -0.5, "spread"),
    Rule("financial_stress", "conditions", "St. Louis Fed financial stress (above 0 is above average)", _level("STLFSI4", "STLFSI4"), 1.0, -0.5, "index"),
    Rule("credit_spread", "conditions", "Baa credit spread against its 10-year median", _credit_spread, 1.0, -0.3, "pp"),
]


# What an area's score is called: at or above +0.5, at or below -0.5, or between.
WORDS: Dict[str, Tuple[str, str, str]] = {
    "growth": ("strong", "mixed", "weak"),
    "inflation": ("hot", "contained", "cool"),
    "policy": ("tight", "neutral", "easy"),
    "conditions": ("stressed", "normal", "loose"),
}
WORD_AT = 0.5


def word(area: str, value: Optional[float]) -> Optional[str]:
    if value is None:
        return None
    high, middle, low = WORDS[area]
    return high if value >= WORD_AT else low if value <= -WORD_AT else middle


def score(inputs: Inputs) -> Scores:
    return score_series(inputs, inputs.run.known_by)


def score_series(source, known_by: date) -> Scores:
    """Score any source of macro series, as known on ``known_by``."""
    series = Series(source)
    scores = Scores(known_by=known_by)
    for rule in RULES:
        figure = rule.figure(series)
        scores.signals.append(Signal(rule, figure, None if figure is None else rule.signal(figure.value)))
    recession = series.latest("USREC")
    if recession is not None:
        scores.facts["nber_recession_latest_month"] = {"month": recession[0].isoformat(), "in_recession": bool(recession[1])}
    return scores
