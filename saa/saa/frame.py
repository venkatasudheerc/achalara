"""A frozen run's inputs as tables: what every calculation starts from.

Only a run's own frozen rows are read (``saa.run_return``, ``saa.run_macro``),
never market data directly, so a run's figures can always be worked out again.

- ``daily``: each fund's daily total return, a column per fund.
- ``monthly``: calendar months chained from the daily returns, only months that
  ended on or before the run's day.
- ``common``: the months every fund in the universe has in full. Estimates use
  these, so each fund is measured over the same span. With the paper's policy that
  begins in July 2010, the first full month of international corporates (PICB).
"""
from dataclasses import dataclass
from datetime import date
from typing import List

import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from saa.models import Run
from saa.policy import Rules


@dataclass
class Inputs:
    run: Run
    rules: Rules
    daily: pd.DataFrame  # day × fund, 0.01 is 1%
    macro: pd.DataFrame  # code, observed, value, known_from

    @property
    def universe(self) -> List[str]:
        return [a.symbol for a in self.rules.assets]

    @property
    def benchmark(self) -> pd.Series:
        return pd.Series({b.symbol: float(b.weight) for b in self.rules.benchmark})

    @property
    def monthly(self) -> pd.DataFrame:
        return monthly(self.daily, self.run.as_of)

    def common(self, symbols: List[str] = None) -> pd.DataFrame:
        """Months every one of ``symbols`` (the universe by default) has in full."""
        return common_months(self.monthly, symbols or self.universe)

    def macro_series(self, code: str) -> pd.Series:
        rows = self.macro[self.macro.code == code]
        return pd.Series(rows.value.values, index=pd.to_datetime(rows.observed), name=code).sort_index()


def monthly(daily: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Calendar months chained from daily returns.

    A fund's first month counts only if its first return is on that month's first
    trading day; the month of ``as_of`` counts only if ``as_of`` is its last
    business day or later.
    """
    daily = daily[daily.index <= pd.Timestamp(as_of)]
    months = (1 + daily).resample("ME").prod(min_count=1) - 1
    days = daily.index
    for symbol in daily.columns:
        first = daily[symbol].first_valid_index()
        if first is None:
            continue
        month_start = days[days.to_period("M") == first.to_period("M")][0]
        if first > month_start:
            months.loc[first + pd.offsets.MonthEnd(0), symbol] = float("nan")
    month_end = pd.Timestamp(as_of) + pd.offsets.MonthEnd(0)
    # The last weekday of as_of's own month: rolled back from the month's end, so a Saturday or
    # Sunday as_of never looks ahead to the next month's end and drops a finished month.
    last_business_day = pd.offsets.BMonthEnd().rollback(month_end)
    if pd.Timestamp(as_of) < last_business_day:
        months = months[months.index < month_end]
    return months


def common_months(months: pd.DataFrame, symbols: List[str]) -> pd.DataFrame:
    """The months from the first one all ``symbols`` have, with no gap after it."""
    table = months[symbols]
    complete = table.notna().all(axis=1)
    if not complete.any():
        return table.iloc[0:0]
    first = complete.idxmax()
    return table.loc[first:].dropna()


def load(db: Session, run: Run, rules: Rules) -> Inputs:
    """A run's frozen inputs, as tables."""
    rows = db.execute(
        text("select symbol, day, ret from saa.run_return where run_id = :r"), {"r": run.id}
    ).all()
    daily = (
        pd.DataFrame(rows, columns=["symbol", "day", "ret"])
        .assign(day=lambda f: pd.to_datetime(f.day), ret=lambda f: f.ret.astype(float))
        .pivot(index="day", columns="symbol", values="ret")
        .sort_index()
    )
    macro_rows = db.execute(
        text("select code, observed, value, known_from from saa.run_macro where run_id = :r order by code, observed"),
        {"r": run.id},
    ).all()
    macro = pd.DataFrame(macro_rows, columns=["code", "observed", "value", "known_from"]).assign(
        value=lambda f: f.value.astype(float)
    )
    return Inputs(run, rules, daily, macro)
