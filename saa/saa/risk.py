"""Risk and return figures for a set of weights, each with its definition.

Every figure comes from code: numpy, pandas and scikit-learn. ``DEFINITIONS``
says how each is worked out, and every report carries it, so a figure is never
read without its basis. Nothing here is copied from ``backend/``.

Conventions, chosen once:
- returns are total returns (dividends included), 0.01 is 1%;
- estimates use monthly returns over the months every fund has (``frame.common``);
- a year is 12 months: an annual volatility is the monthly one times the square
  root of 12, an annual return is the monthly returns chained and taken to a year;
- the portfolio is rebalanced to its weights each month;
- cash is the cash class's own fund (BIL in the paper's policy).
"""
from dataclasses import dataclass, field
from typing import Dict, Optional

import numpy as np
import pandas as pd
from sklearn.covariance import LedoitWolf

MONTHS = 12
LEVEL = 0.95  # for value at risk and expected shortfall

DEFINITIONS: Dict[str, str] = {
    "covariance": "Ledoit-Wolf shrunk covariance of monthly returns, times 12 (a year)",
    "expected_volatility": "the square root of w'Σw, from that covariance",
    "tracking_error": "the square root of (w-b)'Σ(w-b) against the benchmark's weights b",
    "return": "the monthly returns of a portfolio rebalanced each month, chained, as a rate a year",
    "volatility": "the standard deviation of those monthly returns, times the square root of 12",
    "sharpe": "the return less cash's, over the volatility (both a year)",
    "sortino": "the return less cash's, over the downside deviation (months below cash's return)",
    "max_drawdown": "the deepest fall from a month-end high, in the monthly-rebalanced path",
    "var_95": "the monthly return worse than 95% of the months (historical)",
    "cvar_95": "the average of the months worse than that (expected shortfall)",
    "effective_assets": "one over the sum of the squared weights (1 when all is in one fund)",
    "diversification_ratio": "the weighted average of the funds' volatilities over the portfolio's",
}


def covariance(months: pd.DataFrame, shrink: bool = True) -> pd.DataFrame:
    """The covariance of monthly returns, for a year."""
    values = months.to_numpy()
    if shrink:
        estimate = LedoitWolf().fit(values).covariance_
    else:
        estimate = np.cov(values, rowvar=False)
    return pd.DataFrame(estimate * MONTHS, index=months.columns, columns=months.columns)


def _aligned(weights: pd.Series, columns) -> pd.Series:
    unknown = set(weights.index) - set(columns)
    if unknown:
        raise ValueError(f"weights for funds not in the data: {', '.join(sorted(unknown))}")
    return weights.reindex(columns).fillna(0.0)


def annual_return(monthly_returns: pd.Series) -> float:
    growth = float((1 + monthly_returns).prod())
    return growth ** (MONTHS / len(monthly_returns)) - 1


def max_drawdown(monthly_returns: pd.Series) -> float:
    path = (1 + monthly_returns).cumprod()
    peak = np.maximum.accumulate(np.concatenate([[1.0], path.to_numpy()]))[1:]
    return float((path.to_numpy() / peak - 1).min())


@dataclass
class Report:
    """One set of weights' figures. ``None`` where a figure cannot be had."""

    weights: pd.Series
    months: int
    first_month: str
    last_month: str
    figures: Dict[str, Optional[float]] = field(default_factory=dict)

    def lines(self, title: str) -> list:
        out = [f"{title}: {self.months} months, {self.first_month} to {self.last_month}"]
        held = self.weights[self.weights.abs() > 1e-6].sort_values(ascending=False)
        out.append("  Weights: " + ", ".join(f"{s} {w:.1%}" for s, w in held.items()))
        for name, value in self.figures.items():
            if value is None:
                shown = "not available"
            elif name in ("effective_assets", "diversification_ratio", "sharpe", "sortino"):
                shown = f"{value:.2f}"
            else:
                shown = f"{value:.2%}"
            out.append(f"  {name:22} {shown:>9}   {DEFINITIONS[name]}")
        return out


def report(
    weights: pd.Series,
    months: pd.DataFrame,
    benchmark: Optional[pd.Series] = None,
    cash: Optional[str] = None,
    cov: Optional[pd.DataFrame] = None,
) -> Report:
    """Every figure for ``weights`` over ``months`` (each fund a column)."""
    columns = list(months.columns)
    w = _aligned(weights, columns)
    if abs(w.sum() - 1) > 1e-6:
        raise ValueError(f"weights add up to {w.sum():.4f}, not 1")
    sigma = cov if cov is not None else covariance(months)
    sigma = sigma.loc[columns, columns]
    path = months.to_numpy() @ w.to_numpy()
    series = pd.Series(path, index=months.index)
    figures: Dict[str, Optional[float]] = {}
    figures["expected_volatility"] = float(np.sqrt(w @ sigma @ w))
    if benchmark is not None:
        b = _aligned(benchmark, columns)
        d = w - b
        figures["tracking_error"] = float(np.sqrt(d @ sigma @ d))
    figures["return"] = annual_return(series)
    figures["volatility"] = float(series.std(ddof=1) * np.sqrt(MONTHS))
    if cash is not None and cash in months:
        cash_months = months[cash]
        excess = annual_return(series) - annual_return(cash_months)
        figures["sharpe"] = excess / figures["volatility"] if figures["volatility"] else None
        below = np.minimum(series - cash_months, 0.0)
        downside = float(np.sqrt((below**2).mean()) * np.sqrt(MONTHS))
        figures["sortino"] = excess / downside if downside else None
    figures["max_drawdown"] = max_drawdown(series)
    cutoff = float(np.quantile(series, 1 - LEVEL))
    figures["var_95"] = cutoff
    figures["cvar_95"] = float(series[series <= cutoff].mean())
    figures["effective_assets"] = float(1 / (w**2).sum())
    volatilities = np.sqrt(np.diag(sigma))
    figures["diversification_ratio"] = float(w @ volatilities / figures["expected_volatility"])
    return Report(
        weights=w,
        months=len(months),
        first_month=months.index[0].strftime("%Y-%m"),
        last_month=months.index[-1].strftime("%Y-%m"),
        figures=figures,
    )
