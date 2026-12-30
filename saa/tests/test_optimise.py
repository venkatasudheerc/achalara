"""The optimisers and the policy checker, on invented figures whose answers are known."""
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from saa import check, optimise
from saa.models import PolicyAsset, PolicyBenchmark, PolicyLimit
from saa.policy import Rules

SYMBOLS = ["ZZA", "ZZB", "ZZC", "ZZD", "ZZE", "ZZCASH"]


def _context(vols=(0.20, 0.15, 0.10, 0.08, 0.05, 0.01), corr=0.3, seed=3):
    vols = np.array(vols)
    n = len(vols)
    c = np.full((n, n), corr)
    np.fill_diagonal(c, 1.0)
    sigma = pd.DataFrame(np.outer(vols, vols) * c, index=SYMBOLS, columns=SYMBOLS)
    rng = np.random.default_rng(seed)
    mu = pd.Series([0.09, 0.08, 0.07, 0.06, 0.05, 0.04], index=SYMBOLS)
    months = pd.DataFrame(
        rng.multivariate_normal(mu.to_numpy() / 12, sigma.to_numpy() / 12, size=180),
        index=pd.date_range("2010-07-31", periods=180, freq="ME"),
        columns=SYMBOLS,
    )
    return optimise.Context(
        mu=mu, sigma=sigma, months=months, cash_rate=0.04, cash="ZZCASH", equilibrium=mu - 0.005,
        factors={"equity": "ZZA", "bonds": "ZZD"}, factor_targets={"equity": 0.6, "bonds": 0.4},
    )


def test_every_method_gives_whole_long_only_weights_or_says_why():
    ctx = _context()
    candidates = optimise.run_all(ctx)
    assert len(candidates) == 19
    for c in candidates:
        if c.weights is None:
            assert c.why_not
            continue
        assert c.weights.sum() == pytest.approx(1.0)
        assert (c.weights >= -1e-9).all()
        assert list(c.weights.index) == SYMBOLS
    unavailable = {c.method.name for c in candidates if c.weights is None}
    assert unavailable == {"market_cap"}



def test_one_method_failing_leaves_the_others_running(monkeypatch):
    def singular(ctx):
        raise np.linalg.LinAlgError("Singular matrix")

    broken = optimise.Method("inverse_volatility", "heuristic", singular, "invented failure")
    methods = [broken if m.name == "inverse_volatility" else m for m in optimise.METHODS]
    monkeypatch.setattr(optimise, "METHODS", methods)
    candidates = {c.method.name: c for c in optimise.run_all(_context())}
    assert len(candidates) == 19
    assert candidates["inverse_volatility"].weights is None
    assert candidates["inverse_volatility"].why_not == "failed: LinAlgError"
    assert candidates["equal_weight"].weights is not None

def test_the_simple_methods_follow_their_formulas():
    ctx = _context()
    vols = np.sqrt(np.diag(ctx.sigma))
    assert optimise.equal_weight(ctx).to_numpy() == pytest.approx(np.full(6, 1 / 6))
    assert optimise.inverse_volatility(ctx).to_numpy() == pytest.approx((1 / vols) / (1 / vols).sum())
    # Riskier funds: inverse volatility alone is above the target, so it is scaled down to it.
    risky_ctx = _context(vols=(0.40, 0.35, 0.30, 0.25, 0.20, 0.01))
    target = optimise.volatility_target(risky_ctx)
    risky = target.drop("ZZCASH")
    sub = risky_ctx.sigma.loc[risky.index, risky.index]
    assert np.sqrt(risky @ sub @ risky) == pytest.approx(optimise.TARGET_VOLATILITY, rel=1e-6)
    assert target["ZZCASH"] > 0
    # Calmer funds: never borrowed to reach it.
    assert optimise.volatility_target(ctx)["ZZCASH"] == pytest.approx(0.0)


def test_minimum_variance_and_max_sharpe_match_their_closed_forms_when_uncorrelated():
    ctx = _context(corr=0.0)
    var = np.diag(ctx.sigma)
    assert optimise.minimum_variance(ctx).to_numpy() == pytest.approx((1 / var) / (1 / var).sum(), abs=1e-4)
    excess = ctx.mu.to_numpy() - ctx.cash_rate
    expected = np.clip(excess / var, 0, None)
    assert optimise.max_sharpe(ctx).to_numpy() == pytest.approx(expected / expected.sum(), abs=5e-4)


def test_risk_parity_gives_each_fund_the_same_share_of_risk():
    ctx = _context()
    w = optimise.risk_parity(ctx).to_numpy()
    s = ctx.sigma.to_numpy()
    contributions = w * (s @ w)
    assert contributions / contributions.sum() == pytest.approx(np.full(6, 1 / 6), abs=1e-4)


def test_min_correlation_is_not_max_diversification():
    ctx = _context(corr=0.3)
    ctx.sigma.loc["ZZA", "ZZB"] = ctx.sigma.loc["ZZB", "ZZA"] = 0.9 * 0.20 * 0.15
    assert not np.allclose(optimise.min_correlation(ctx), optimise.max_diversification(ctx), atol=1e-3)


def test_the_drawdown_constrained_portfolio_keeps_its_fall_within_the_limit():
    ctx = _context()
    w = optimise.max_drawdown_constrained(ctx)
    path = np.cumsum(ctx.months.to_numpy() @ w.to_numpy())
    peak = np.maximum.accumulate(np.concatenate([[0.0], path]))[1:]
    assert (peak - path).max() <= optimise.MAX_DRAWDOWN + 1e-6


def test_the_two_factor_portfolio_carries_the_benchmarks_exposures():
    ctx = _context()
    w = optimise.two_factor(ctx)
    x = np.column_stack([np.ones(len(ctx.months)), ctx.months.ZZA, ctx.months.ZZD])
    betas = np.array([np.linalg.lstsq(x, ctx.months[s], rcond=None)[0][1:] for s in SYMBOLS])
    assert betas.T @ w.to_numpy() == pytest.approx([0.6, 0.4], abs=1e-6)


def _rules(limits):
    assets = [PolicyAsset(code=s.lower(), name=s, group="other", symbol=s) for s in SYMBOLS]
    return Rules("zz", 1, "someone", assets, [PolicyBenchmark(symbol="ZZA", weight=Decimal("1"))], limits)


def _limit(code, hard, low=None, high=None):
    return PolicyLimit(code=code, hard=hard, low=low, high=high, description=code)


def test_the_checker_refuses_a_hard_breach_and_flags_a_soft_miss_with_its_side():
    ctx = _context()
    rules = _rules(
        [
            _limit("long_only", True, Decimal(0), Decimal(1)),
            _limit("tracking_error", True, None, Decimal("0.06")),
            _limit("volatility", False, Decimal("0.08"), Decimal("0.12")),
        ]
    )
    cash_only = pd.Series(0.0, index=SYMBOLS)
    cash_only["ZZCASH"] = 1.0
    f = check.figures(cash_only, rules, ctx.mu, ctx.sigma, ctx.months, inflation=0.02)
    verdict = check.check(f, rules)
    assert verdict.refused and verdict.broken_hard == ["tracking_error"]
    assert verdict.summary() == "refused: breaks tracking_error (above)"
    same = pd.Series(0.0, index=SYMBOLS)
    same["ZZA"] = 1.0
    verdict = check.check(check.figures(same, rules, ctx.mu, ctx.sigma, ctx.months, 0.02), rules)
    assert not verdict.refused and verdict.summary() == "flagged: misses volatility (above)"


def test_a_limit_with_no_check_is_an_error():
    ctx = _context()
    rules = _rules([_limit("leverage", True, None, Decimal(1))])
    f = check.figures(optimise.equal_weight(ctx), rules, ctx.mu, ctx.sigma, ctx.months, 0.02)
    with pytest.raises(KeyError, match="no check: leverage"):
        check.check(f, rules)


def test_no_breakeven_inflation_refuses_the_real_return_check_with_its_reason():
    ctx = _context()
    soft = _rules([_limit("real_return", False, Decimal("0.03"), None)])
    f = check.figures(optimise.equal_weight(ctx), soft, ctx.mu, ctx.sigma, ctx.months, inflation=None)
    verdict = check.check(f, soft)
    assert not verdict.refused and verdict.flags == ["real_return"]
    assert "no 10-year breakeven inflation was known" in verdict.results[0][3]
    hard = _rules([_limit("real_return", True, Decimal("0.03"), None)])
    assert check.check(check.figures(optimise.equal_weight(ctx), hard, ctx.mu, ctx.sigma, ctx.months, None), hard).refused


def test_a_long_reason_is_shortened_to_fit_its_column():
    from saa import pipeline

    long = "the solver said " + "x" * 400
    short = pipeline.fit(long)
    assert len(short) == pipeline.WORDS and short.endswith("…") and short.startswith("the solver said")
    assert pipeline.fit("no data") == "no data" and pipeline.fit(None) is None
