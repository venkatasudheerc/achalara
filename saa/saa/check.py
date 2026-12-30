"""The policy checker: a candidate portfolio against its policy version's limits.

A hard limit is never broken: a candidate that breaks one is refused (and kept on
record as refused). A soft limit may be missed only with a written reason: a miss
is flagged, for the owner to answer. Every limit in the version must have a check
here (``CHECKS``); one that does not is an error, so a new kind of limit cannot
pass unchecked.

Figures, each as ``risk.py`` defines it: expected return and volatility from the
run's estimates and covariance; tracking error against the benchmark ex ante; the
deepest fall: the deeper of the fall over the months every fund has (from July
2010 with the paper's policy) and the 2008 stress test's (``stress.py``). Real
return is the expected return less 10-year breakeven inflation.
"""
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from saa import risk
from saa.policy import Rules

TOLERANCE = 1e-6


@dataclass
class Figures:
    """What the checks read, for one candidate."""

    weights: pd.Series
    universe: List[str]
    expected_return: float
    expected_volatility: float
    tracking_error: float
    max_drawdown: float
    inflation: Optional[float]  # 10-year breakeven; None when none was known
    months: str  # the span the drawdown is measured over
    stress: Optional["object"] = None  # the 2008 test (stress.Stress), when run

    @property
    def worst_fall(self) -> float:
        """The deeper of the fall over the months on file and the 2008 test's."""
        return min(self.max_drawdown, self.stress.fall) if self.stress is not None else self.max_drawdown


def figures(
    weights: pd.Series,
    rules: Rules,
    mu: pd.Series,
    sigma_all: pd.DataFrame,
    months: pd.DataFrame,
    inflation: Optional[float],
    all_months: Optional[pd.DataFrame] = None,
) -> Figures:
    """``all_months``: every fund's monthly returns since launch, for the 2008 test."""
    """``sigma_all`` covers the universe and the benchmark's funds; ``months`` the universe."""
    universe = [a.symbol for a in rules.assets]
    symbols = list(sigma_all.columns)
    w = weights.reindex(symbols).fillna(0.0)
    b = pd.Series({x.symbol: float(x.weight) for x in rules.benchmark}).reindex(symbols).fillna(0.0)
    d = w - b
    path = months[universe].to_numpy() @ weights.reindex(universe).fillna(0.0).to_numpy()
    return Figures(
        weights=weights,
        universe=universe,
        expected_return=float(weights.reindex(universe).fillna(0.0) @ mu.reindex(universe)),
        expected_volatility=float(np.sqrt(w @ sigma_all @ w)),
        tracking_error=float(np.sqrt(d @ sigma_all @ d)),
        max_drawdown=risk.max_drawdown(pd.Series(path)),
        inflation=inflation,
        months=f"{months.index[0]:%Y-%m} to {months.index[-1]:%Y-%m}",
        stress=None if all_months is None else _stress(weights.reindex(universe).fillna(0.0), all_months),
    )


def _stress(weights, all_months):
    from saa import stress

    try:
        return stress.run(weights, all_months)
    except ValueError:
        return None


def _within(value: float, low: Optional[float], high: Optional[float]) -> bool:
    return (low is None or value >= low - TOLERANCE) and (high is None or value <= high + TOLERANCE)


def _universe(f: Figures, low, high) -> Tuple[bool, str]:
    outside = [s for s, v in f.weights.items() if s not in f.universe and abs(v) > TOLERANCE]
    return not outside, ("only the listed funds" if not outside else f"holds {', '.join(outside)}")


def _long_only(f: Figures, low, high) -> Tuple[bool, str]:
    total = float(f.weights.sum())
    ok = all(_within(v, low, high) for v in f.weights) and abs(total - 1) <= 1e-4
    return ok, f"weights from {f.weights.min():.1%} to {f.weights.max():.1%}, adding to {total:.2%}"


def _tracking_error(f: Figures, low, high) -> Tuple[bool, str]:
    return _within(f.tracking_error, low, high), f"expected tracking error {f.tracking_error:.2%}"


def _real_return(f: Figures, low, high) -> Tuple[bool, str]:
    if f.inflation is None:  # refused with its reason, never a crash
        return False, "no 10-year breakeven inflation was known, so the real return cannot be checked"
    real = f.expected_return - f.inflation
    return _within(real, low, high), f"expected {f.expected_return:.2%} less inflation {f.inflation:.2%} = {real:.2%}"


def _volatility(f: Figures, low, high) -> Tuple[bool, str]:
    return _within(f.expected_volatility, low, high), f"expected volatility {f.expected_volatility:.2%}"


def _max_drawdown(f: Figures, low, high) -> Tuple[bool, str]:
    said = f"deepest fall {f.max_drawdown:.1%}, {f.months}"
    if f.stress is not None:
        said += f"; in 2008 {f.stress.said()}"
    return _within(f.worst_fall, low, high), said


CHECKS: Dict[str, Callable[[Figures, Optional[float], Optional[float]], Tuple[bool, str]]] = {
    "universe": _universe,
    "long_only": _long_only,
    "tracking_error": _tracking_error,
    "real_return": _real_return,
    "volatility": _volatility,
    "max_drawdown": _max_drawdown,
}


@dataclass
class Verdict:
    refused: bool
    results: List[Tuple[str, bool, bool, str]] = field(default_factory=list)  # code, hard, ok, said
    sides: Dict[str, str] = field(default_factory=dict)  # a missed limit: above or below

    @property
    def broken_hard(self) -> List[str]:
        return [code for code, hard, ok, _ in self.results if hard and not ok]

    @property
    def flags(self) -> List[str]:
        return [code for code, hard, ok, _ in self.results if not hard and not ok]

    def _named(self, codes: List[str]) -> str:
        return ", ".join(f"{c} ({self.sides[c]})" if c in self.sides else c for c in codes)

    def summary(self) -> str:
        if self.refused:
            return "refused: breaks " + self._named(self.broken_hard)
        return "within every limit" if not self.flags else "flagged: misses " + self._named(self.flags)


# The figure each ranged limit is read against, to say which side a miss is on.
VALUES: Dict[str, Callable[[Figures], float]] = {
    "tracking_error": lambda f: f.tracking_error,
    "real_return": lambda f: None if f.inflation is None else f.expected_return - f.inflation,
    "volatility": lambda f: f.expected_volatility,
    "max_drawdown": lambda f: f.worst_fall,
}


def check(f: Figures, rules: Rules) -> Verdict:
    results, sides = [], {}
    for limit in rules.limits:
        test = CHECKS.get(limit.code)
        if test is None:
            raise KeyError(f"the policy has a limit with no check: {limit.code}")
        low = None if limit.low is None else float(limit.low)
        high = None if limit.high is None else float(limit.high)
        ok, said = test(f, low, high)
        results.append((limit.code, limit.hard, ok, said))
        value = VALUES.get(limit.code, lambda f: None)(f)
        if not ok and value is not None:
            sides[limit.code] = "below" if low is not None and value < low else "above"
    return Verdict(refused=any(hard and not ok for _, hard, ok, _ in results), results=results, sides=sides)
