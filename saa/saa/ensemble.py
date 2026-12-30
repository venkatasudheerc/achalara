"""The seven ways of combining the candidates into one portfolio (the paper's CIO).

Only candidates within every hard limit are combined. Each ensemble is a plain
rule, listed in ``ENSEMBLES`` with what it does, and is checked against the policy
like a candidate. Choosing among them is judgment, left for later: the engine
shows them all.

Two need what is not built yet and say so: regime-conditional weighting needs the
macro reading (Phase 2), and composite-score weighting needs scoring rules no one
has designed (regime fit, estimation robustness, use of the estimates).
"""
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

import numpy as np
import pandas as pd

from saa import optimise, risk

TRIM = 0.1  # the share of candidates dropped at each end by the trimmed mean


@dataclass
class Pool:
    """The candidates within every hard limit, and the run's figures."""

    weights: Dict[str, pd.Series]  # candidate name → weights
    tracking_error: Dict[str, float]
    ctx: optimise.Context

    def frame(self) -> pd.DataFrame:
        return pd.DataFrame(self.weights)  # fund × candidate


def _normal(w: pd.Series) -> pd.Series:
    w = w.clip(lower=0)
    if w.sum() <= 0:
        raise optimise.NotAvailable("no weight left to combine")
    return w / w.sum()


def _by(pool: Pool, scores: Dict[str, float]) -> pd.Series:
    s = pd.Series(scores).clip(lower=0)
    if s.sum() <= 0:
        raise optimise.NotAvailable("no candidate scores above nothing")
    return _normal(pool.frame()[s.index] @ (s / s.sum()))


def simple_average(pool: Pool) -> pd.Series:
    return _normal(pool.frame().mean(axis=1))


def inverse_tracking_error(pool: Pool) -> pd.Series:
    return _by(pool, {n: 1 / max(te, 1e-4) for n, te in pool.tracking_error.items()})


def backtest_sharpe(pool: Pool) -> pd.Series:
    months, cash = pool.ctx.months, pool.ctx.cash
    scores = {}
    for name, w in pool.weights.items():
        path = pd.Series(months.to_numpy() @ w.reindex(months.columns).fillna(0).to_numpy(), index=months.index)
        vol = path.std(ddof=1) * np.sqrt(12)
        excess = risk.annual_return(path) - (risk.annual_return(months[cash]) if cash else 0.0)
        scores[name] = excess / vol if vol else 0.0
    return _by(pool, scores)


def meta_optimisation(pool: Pool) -> pd.Series:
    """The candidates as funds: their monthly returns and expected returns, then the
    mix of them with the most expected return over cash for its volatility."""
    months = pool.ctx.months
    names = list(pool.weights)
    paths = pd.DataFrame({n: months.to_numpy() @ pool.weights[n].reindex(months.columns).fillna(0).to_numpy() for n in names}, index=months.index)
    mu = pd.Series({n: float(pool.weights[n].reindex(pool.ctx.mu.index).fillna(0) @ pool.ctx.mu) for n in names})
    sub = optimise.Context(
        mu=mu, sigma=risk.covariance(paths), months=paths, cash_rate=pool.ctx.cash_rate, cash=None, equilibrium=mu
    )
    mix = optimise.max_sharpe(sub)
    return _normal(pool.frame()[names] @ mix)


def trimmed_mean(pool: Pool) -> pd.Series:
    frame = pool.frame()
    n = frame.shape[1]
    if n < 3:
        raise optimise.NotAvailable("fewer than three candidates to trim")
    k = max(1, int(np.floor(TRIM * n)))  # at least the highest and the lowest
    values = np.sort(frame.to_numpy(), axis=1)[:, k : frame.shape[1] - k]
    return _normal(pd.Series(values.mean(axis=1), index=frame.index))


def regime_conditional(pool: Pool) -> pd.Series:
    raise optimise.NotAvailable("needs the macro reading (Phase 2)")


def composite_score(pool: Pool) -> pd.Series:
    raise optimise.NotAvailable("needs scoring rules not yet designed (regime fit, estimation robustness, use of the estimates)")


@dataclass(frozen=True)
class Ensemble:
    name: str
    run: Callable[[Pool], pd.Series]
    does: str


ENSEMBLES: List[Ensemble] = [
    Ensemble("simple_average", simple_average, "the average of the candidates' weights"),
    Ensemble("inverse_tracking_error", inverse_tracking_error, "each candidate weighted by one over its tracking error"),
    Ensemble("backtest_sharpe", backtest_sharpe, "each candidate weighted by its Sharpe ratio over the months on file (in-sample)"),
    Ensemble("meta_optimisation", meta_optimisation, "the candidates as funds: the mix of them with the most return for its risk"),
    Ensemble("regime_conditional", regime_conditional, "candidates weighted by how they did in regimes like today's"),
    Ensemble("composite_score", composite_score, "candidates weighted by a score of several measures"),
    Ensemble("trimmed_mean", trimmed_mean, f"each fund's weight averaged after dropping the candidates' top and bottom {TRIM:.0%} (at least one each)"),
]


@dataclass
class Combined:
    ensemble: Ensemble
    weights: Optional[pd.Series]
    why_not: Optional[str] = None


def combine(pool: Pool) -> List[Combined]:
    if not pool.weights:
        return [Combined(e, None, "no candidate is within every hard limit") for e in ENSEMBLES]
    out = []
    for e in ENSEMBLES:
        try:
            out.append(Combined(e, e.run(pool)))
        except optimise.NotAvailable as reason:
            out.append(Combined(e, None, str(reason)))
    return out
