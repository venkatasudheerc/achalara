"""The 19 ways of building a portfolio, in the paper's five groups.

Each method is one function of a run's figures (``Context``) that gives long-only
weights adding up to 1 over the policy's universe, or says why it cannot. Every
one is listed once in ``METHODS`` with its group and what it does; a setting a
method needs is stated there and in the result. None applies the policy's
limits: the checker (``check.py``) does, so a candidate that breaks a hard limit
is kept on record and marked refused, as in the paper.

Solved with CVXPY (Clarabel), except hierarchical risk parity and tail-risk parity,
from skfolio.
"""
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

import cvxpy as cp
import numpy as np
import pandas as pd

from saa import risk

RISK_AVERSION = 2.5  # as the equilibrium uses
TARGET_VOLATILITY = 0.10  # the middle of the paper's policy band, 8% to 12%
TAU = 0.05  # Black-Litterman's scale of the equilibrium's uncertainty
ROBUST_KAPPA = 1.0  # how far the robust method guards against error in the returns
RESAMPLES = 100
SEED = 20261228  # recorded, so a resampled result can be worked out again
MAX_DRAWDOWN = 0.25  # the paper's policy: no fall deeper than 25%
CVAR_LEVEL = 0.95


class NotAvailable(Exception):
    """A method that cannot run on these figures, with the reason."""


@dataclass
class Context:
    """What every method works from, for one run."""

    mu: pd.Series  # each fund's expected return a year (the blend)
    sigma: pd.DataFrame  # the covariance of the universe, a year
    months: pd.DataFrame  # monthly returns of the universe, the months every fund has
    cash_rate: float  # today's 3-month yield
    cash: Optional[str]  # the cash class's fund
    equilibrium: pd.Series  # Black-Litterman's equilibrium returns
    factors: Dict[str, str] = field(default_factory=lambda: {"equity": "SPY", "bonds": "IEF"})
    factor_targets: Dict[str, float] = field(default_factory=lambda: {"equity": 0.6, "bonds": 0.4})

    @property
    def symbols(self) -> List[str]:
        return list(self.sigma.columns)


def _weights(ctx: Context, values) -> pd.Series:
    w = np.clip(np.asarray(values, dtype=float).ravel(), 0, None)
    if not np.isfinite(w).all() or w.sum() <= 0:
        raise NotAvailable("the solver found no portfolio")
    return pd.Series(w / w.sum(), index=ctx.symbols)


def _solve(problem: cp.Problem) -> None:
    """Clarabel first; SCS if Clarabel fails. A problem neither solves is not available."""
    for solver in (cp.CLARABEL, cp.SCS):
        try:
            problem.solve(solver=solver)
        except cp.error.SolverError:
            continue
        if problem.status in ("optimal", "optimal_inaccurate"):
            return
    raise NotAvailable(f"no solver found an answer (last: {problem.status})")


def _psd(ctx: Context) -> np.ndarray:
    s = ctx.sigma.to_numpy()
    return cp.psd_wrap((s + s.T) / 2)


# A. Heuristic


def equal_weight(ctx: Context) -> pd.Series:
    return _weights(ctx, np.ones(len(ctx.symbols)))


def market_cap(ctx: Context) -> pd.Series:
    raise NotAvailable("no market weights for the asset classes on file (the owner chose not to use them)")


def inverse_volatility(ctx: Context) -> pd.Series:
    return _weights(ctx, 1 / np.sqrt(np.diag(ctx.sigma)))


def inverse_variance(ctx: Context) -> pd.Series:
    return _weights(ctx, 1 / np.diag(ctx.sigma))


def volatility_target(ctx: Context) -> pd.Series:
    """Inverse volatility, scaled to the target volatility, the rest in cash; never borrowed."""
    if ctx.cash is None:
        raise NotAvailable("no cash class to hold the rest in")
    risky = inverse_volatility(ctx).drop(ctx.cash)
    risky /= risky.sum()
    vol = float(np.sqrt(risky @ ctx.sigma.loc[risky.index, risky.index] @ risky))
    scale = min(1.0, TARGET_VOLATILITY / vol)
    w = (risky * scale).reindex(ctx.symbols).fillna(0.0)
    w[ctx.cash] += 1 - scale
    return _weights(ctx, w)


# B. Return-optimised


def _max_sharpe(ctx: Context, mu: np.ndarray) -> pd.Series:
    excess = mu - ctx.cash_rate
    if (excess <= 0).all():
        raise NotAvailable("no fund is expected to beat cash")
    y = cp.Variable(len(mu))
    _solve(cp.Problem(cp.Minimize(cp.quad_form(y, _psd(ctx))), [excess @ y == 1, y >= 0]))
    return _weights(ctx, y.value)


def max_sharpe(ctx: Context) -> pd.Series:
    return _max_sharpe(ctx, ctx.mu.to_numpy())


def black_litterman(ctx: Context) -> pd.Series:
    """The equilibrium, moved toward the blended estimates (each a view of equal
    confidence), then the most return for the risk."""
    s = ctx.sigma.to_numpy()
    prior = ctx.equilibrium.reindex(ctx.symbols)
    if prior.isna().any():
        raise NotAvailable("no equilibrium return for every fund")
    omega = np.diag(np.diag(TAU * s))
    inv_prior, inv_omega = np.linalg.inv(TAU * s), np.linalg.inv(omega)
    posterior = np.linalg.solve(inv_prior + inv_omega, inv_prior @ prior.to_numpy() + inv_omega @ ctx.mu.to_numpy())
    return _max_sharpe(ctx, posterior)


def robust_mean_variance(ctx: Context) -> pd.Series:
    """Mean-variance that discounts each fund's return by the error its estimate could hold."""
    s = ctx.sigma.to_numpy()
    error = np.sqrt(np.diag(s) / len(ctx.months) * 12)  # the standard error of each fund's yearly mean
    w = cp.Variable(len(ctx.symbols))
    objective = ctx.mu.to_numpy() @ w - ROBUST_KAPPA * cp.norm(cp.multiply(error, w), 2) - RISK_AVERSION / 2 * cp.quad_form(w, _psd(ctx))
    _solve(cp.Problem(cp.Maximize(objective), [cp.sum(w) == 1, w >= 0]))
    return _weights(ctx, w.value)


def resampled_frontier(ctx: Context) -> pd.Series:
    """Michaud's resampling: the most-return-for-risk portfolio of many re-estimated
    worlds, averaged."""
    rng = np.random.default_rng(SEED)
    n = len(ctx.months)
    mu_m, s_m = ctx.mu.to_numpy() / 12, ctx.sigma.to_numpy() / 12
    found = []
    for _ in range(RESAMPLES):
        draw = rng.multivariate_normal(mu_m, s_m, size=n)
        sample = Context(
            mu=pd.Series(draw.mean(axis=0) * 12, index=ctx.symbols),
            sigma=pd.DataFrame(np.cov(draw, rowvar=False) * 12, index=ctx.symbols, columns=ctx.symbols),
            months=ctx.months,
            cash_rate=ctx.cash_rate,
            cash=ctx.cash,
            equilibrium=ctx.equilibrium,
        )
        try:
            found.append(max_sharpe(sample))
        except NotAvailable:
            continue
    if not found:
        raise NotAvailable("no resample gave a portfolio")
    return _weights(ctx, pd.concat(found, axis=1).mean(axis=1))


def mean_downside(ctx: Context) -> pd.Series:
    """The most return over cash for the downside: months below cash's return only."""
    excess = ctx.mu.to_numpy() - ctx.cash_rate
    if (excess <= 0).all():
        raise NotAvailable("no fund is expected to beat cash")
    r = ctx.months.to_numpy()
    floor = ctx.cash_rate / 12
    y = cp.Variable(len(ctx.symbols))
    shortfall = cp.pos(floor * cp.sum(y) - r @ y)
    _solve(cp.Problem(cp.Minimize(cp.sum_squares(shortfall)), [excess @ y == 1, y >= 0]))
    return _weights(ctx, y.value)


# C. Risk-structured


def minimum_variance(ctx: Context) -> pd.Series:
    w = cp.Variable(len(ctx.symbols))
    _solve(cp.Problem(cp.Minimize(cp.quad_form(w, _psd(ctx))), [cp.sum(w) == 1, w >= 0]))
    return _weights(ctx, w.value)


def risk_parity(ctx: Context) -> pd.Series:
    """Equal risk contribution: each fund adds the same share of the portfolio's risk."""
    n = len(ctx.symbols)
    y = cp.Variable(n)
    _solve(cp.Problem(cp.Minimize(0.5 * cp.quad_form(y, _psd(ctx)) - cp.sum(cp.log(y)) / n), [y >= 1e-8]))
    return _weights(ctx, y.value)


def hierarchical_risk_parity(ctx: Context) -> pd.Series:
    from skfolio.optimization import HierarchicalRiskParity

    model = HierarchicalRiskParity().fit(ctx.months.to_numpy())
    return _weights(ctx, model.weights_)


def max_diversification(ctx: Context) -> pd.Series:
    vols = np.sqrt(np.diag(ctx.sigma))
    y = cp.Variable(len(ctx.symbols))
    _solve(cp.Problem(cp.Minimize(cp.quad_form(y, _psd(ctx))), [vols @ y == 1, y >= 0]))
    return _weights(ctx, y.value)


def min_correlation(ctx: Context) -> pd.Series:
    """A simple form of Varadi's minimum correlation algorithm: each fund weighted by
    one less its average correlation with the others, over its volatility. (Minimum
    variance of the correlations, scaled by volatility, would be max diversification
    again: the two are the same portfolio.)"""
    vols = np.sqrt(np.diag(ctx.sigma))
    corr = ctx.sigma.to_numpy() / np.outer(vols, vols)
    n = len(ctx.symbols)
    average = (corr.sum(axis=1) - 1) / (n - 1)
    return _weights(ctx, np.clip(1 - average, 0, None) / vols)


# D. Non-traditional


def min_cvar(ctx: Context) -> pd.Series:
    """The least expected shortfall: the average of the worst 5% of months (Rockafellar-Uryasev)."""
    r = ctx.months.to_numpy()
    t, n = r.shape
    w, alpha, u = cp.Variable(n), cp.Variable(), cp.Variable(t)
    loss = -r @ w
    _solve(
        cp.Problem(
            cp.Minimize(alpha + cp.sum(u) / ((1 - CVAR_LEVEL) * t)),
            [u >= loss - alpha, u >= 0, cp.sum(w) == 1, w >= 0],
        )
    )
    return _weights(ctx, w.value)


def max_drawdown_constrained(ctx: Context) -> pd.Series:
    """The most expected return whose path over the months on file never fell more than
    25% from a high (drawdown of the added-up, not chained, returns: a linear test)."""
    r = ctx.months.to_numpy()
    t, n = r.shape
    w, peak = cp.Variable(n), cp.Variable(t)
    path = cp.cumsum(r @ w)
    constraints = [cp.sum(w) == 1, w >= 0, peak >= path, peak >= 0, peak - path <= MAX_DRAWDOWN]
    constraints += [peak[1:] >= peak[:-1]]
    _solve(cp.Problem(cp.Maximize(ctx.mu.to_numpy() @ w), constraints))
    return _weights(ctx, w.value)


def tail_risk_parity(ctx: Context) -> pd.Series:
    """Each fund adds the same share of the portfolio's expected shortfall."""
    from skfolio import RiskMeasure
    from skfolio.optimization import RiskBudgeting

    from skfolio.exceptions import ConvexOptimizationError

    for solver in ("CLARABEL", "SCS"):
        try:
            model = RiskBudgeting(risk_measure=RiskMeasure.CVAR, solver=solver).fit(ctx.months.to_numpy())
        except ConvexOptimizationError:
            continue
        return _weights(ctx, model.weights_)
    raise NotAvailable("no solver found an answer")


def two_factor(ctx: Context) -> pd.Series:
    """The Total Portfolio Approach with two factors: the mix with the benchmark's
    exposure to stocks (SPY) and bonds (IEF), and the least risk of its own beside them."""
    names = list(ctx.factors)
    missing = [ctx.factors[f] for f in names if ctx.factors[f] not in ctx.months]
    if missing:
        raise NotAvailable(f"factor funds not in the universe: {', '.join(missing)}")
    x = np.column_stack([np.ones(len(ctx.months))] + [ctx.months[ctx.factors[f]] for f in names])
    betas, residual = [], []
    for symbol in ctx.symbols:
        coef, *_ = np.linalg.lstsq(x, ctx.months[symbol].to_numpy(), rcond=None)
        betas.append(coef[1:])
        residual.append(float(np.var(ctx.months[symbol].to_numpy() - x @ coef) * 12))
    betas = np.array(betas)
    w = cp.Variable(len(ctx.symbols))
    constraints = [cp.sum(w) == 1, w >= 0] + [betas[:, i] @ w == ctx.factor_targets[f] for i, f in enumerate(names)]
    _solve(cp.Problem(cp.Minimize(cp.sum(cp.multiply(np.array(residual), cp.square(w)))), constraints))
    return _weights(ctx, w.value)


@dataclass(frozen=True)
class Method:
    name: str
    group: str
    run: Callable[[Context], pd.Series]
    does: str


METHODS: List[Method] = [
    Method("equal_weight", "heuristic", equal_weight, "the same weight in every fund"),
    Method("market_cap", "heuristic", market_cap, "each class at its share of the world's markets"),
    Method("inverse_volatility", "heuristic", inverse_volatility, "weights in proportion to one over each fund's volatility"),
    Method("inverse_variance", "heuristic", inverse_variance, "weights in proportion to one over each fund's variance"),
    Method("volatility_target", "heuristic", volatility_target, f"inverse volatility scaled to {TARGET_VOLATILITY:.0%} volatility, the rest in cash"),
    Method("max_sharpe", "return", max_sharpe, "the most expected return over cash for its volatility"),
    Method("black_litterman", "return", black_litterman, f"the equilibrium moved toward the estimates (tau {TAU}), then the most return for its risk"),
    Method("robust_mean_variance", "return", robust_mean_variance, f"mean-variance discounting each return by its estimate's error (kappa {ROBUST_KAPPA}, risk aversion {RISK_AVERSION})"),
    Method("resampled_frontier", "return", resampled_frontier, f"the most return for risk over {RESAMPLES} resampled worlds, averaged (seed {SEED})"),
    Method("mean_downside", "return", mean_downside, "the most expected return over cash for its downside (months below cash)"),
    Method("minimum_variance", "risk", minimum_variance, "the least volatility"),
    Method("risk_parity", "risk", risk_parity, "each fund adding the same share of the risk"),
    Method("hierarchical_risk_parity", "risk", hierarchical_risk_parity, "risk shared down a tree of the funds grouped by how they move together"),
    Method("max_diversification", "risk", max_diversification, "the highest ratio of the funds' volatilities to the portfolio's"),
    Method("min_correlation", "risk", min_correlation, "each fund by one less its average correlation with the others, over its volatility"),
    Method("min_cvar", "non-traditional", min_cvar, f"the least expected shortfall at {CVAR_LEVEL:.0%}"),
    Method("max_drawdown_constrained", "non-traditional", max_drawdown_constrained, f"the most expected return with no fall over {MAX_DRAWDOWN:.0%} in the months on file"),
    Method("tail_risk_parity", "non-traditional", tail_risk_parity, "each fund adding the same share of the expected shortfall"),
    Method("two_factor", "non-traditional", two_factor, "60/40's exposure to stocks (SPY) and bonds (IEF), with the least risk of its own"),
]


@dataclass
class Candidate:
    method: Method
    weights: Optional[pd.Series]
    why_not: Optional[str] = None


def run_all(ctx: Context) -> List[Candidate]:
    """Every method on one run's figures; a method that cannot run says why, and the
    others still run."""
    from skfolio.exceptions import ConvexOptimizationError

    out = []
    for method in METHODS:
        try:
            out.append(Candidate(method, method.run(ctx)))
        except NotAvailable as reason:
            out.append(Candidate(method, None, str(reason)))
        except ConvexOptimizationError:
            out.append(Candidate(method, None, "skfolio's solver found no answer"))
        except Exception as error:  # noqa: BLE001  (any other failure is this method's alone)
            # A singular matrix (LinAlgError) or any library error stops only this method.
            out.append(Candidate(method, None, f"failed: {type(error).__name__}"))
    return out


def context(inputs, estimates) -> Context:
    """The figures for one run: blended returns, the universe's covariance, its months."""
    from saa.returns import Methods

    universe = inputs.universe
    months = inputs.common(universe)
    blend = pd.Series({e.symbol: e.blend for e in estimates})
    if blend.isna().any():
        raise NotAvailable(f"no expected return for {', '.join(blend[blend.isna()].index)}")
    methods = Methods(inputs)
    equilibrium = pd.Series({s: e.value for s, e in methods.equilibrium_all().items()})
    cash = next((a.symbol for a in inputs.rules.assets if a.code == "cash"), None)
    return Context(
        mu=blend.reindex(universe),
        sigma=risk.covariance(months),
        months=months,
        cash_rate=methods.cash_rate,
        cash=cash,
        equilibrium=equilibrium,
    )
