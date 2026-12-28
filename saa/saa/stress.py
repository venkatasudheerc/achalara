"""The 2008 stress test: a portfolio's fall from October 2007 to March 2009.

Estimates use the months every fund has (July 2010 on with the paper's policy),
which leave out 2008, the fall the policy's drawdown limit is for. So each
portfolio is also run through those months: in a month a fund has no price (PICB
before June 2010; BWX and EMB in late 2007), its weight is spread across the
others in proportion that month, as the owner chose (2026-12-28). No return is
made up for it. The result says which funds were spread and for how many months.

The portfolio is rebalanced monthly, and its fall is the deepest from a month-end
high within the window (``risk.max_drawdown``).
"""
from dataclasses import dataclass, field
from datetime import date
from typing import Dict

import numpy as np
import pandas as pd

from saa import risk

STRESS_FROM = date(2007, 10, 1)  # the month of the market's high
STRESS_TO = date(2009, 3, 31)  # the month of its low


@dataclass
class Stress:
    fall: float
    months: int
    spread: Dict[str, int] = field(default_factory=dict)  # fund → months its weight was spread

    def said(self) -> str:
        text = f"{self.fall:.1%} from {STRESS_FROM:%Y-%m} to {STRESS_TO:%Y-%m}"
        if self.spread:
            text += " (spread: " + ", ".join(f"{s} {n} months" for s, n in sorted(self.spread.items())) + ")"
        return text


def run(weights: pd.Series, monthly: pd.DataFrame) -> Stress:
    """``monthly`` holds every fund's monthly returns, empty where it had no price."""
    window = monthly.loc[pd.Timestamp(STRESS_FROM) : pd.Timestamp(STRESS_TO), weights.index]
    held = weights[weights > 1e-9]
    path, spread = [], {}
    for _, row in window.iterrows():
        priced = row[held.index].notna()
        if not priced.any():
            continue
        for symbol in held.index[~priced]:
            spread[symbol] = spread.get(symbol, 0) + 1
        w = held[priced] / held[priced].sum()
        path.append(float(np.dot(w, row[w.index])))
    if not path:
        raise ValueError("no fund the portfolio holds has prices in the stress months")
    return Stress(fall=risk.max_drawdown(pd.Series(path)), months=len(path), spread=spread)
