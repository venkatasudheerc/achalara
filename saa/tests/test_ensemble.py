"""The ensembles, on invented candidates."""
import numpy as np
import pandas as pd
import pytest

from saa import ensemble, optimise
from tests.test_optimise import SYMBOLS, _context


def _pool(weights):
    ctx = _context()
    return ensemble.Pool(weights=weights, tracking_error={n: 0.02 * (i + 1) for i, n in enumerate(weights)}, ctx=ctx)


def _w(*values):
    return pd.Series(values, index=SYMBOLS)


def test_the_average_and_the_inverse_tracking_error():
    pool = _pool({"a": _w(1, 0, 0, 0, 0, 0), "b": _w(0, 1, 0, 0, 0, 0)})
    assert ensemble.simple_average(pool).tolist() == pytest.approx([0.5, 0.5, 0, 0, 0, 0])
    # tracking errors of 2% and 4%: weights two to one
    assert ensemble.inverse_tracking_error(pool).tolist() == pytest.approx([2 / 3, 1 / 3, 0, 0, 0, 0])


def test_the_trimmed_mean_drops_at_least_the_highest_and_lowest():
    pool = _pool({n: _w(v, 1 - v, 0, 0, 0, 0) for n, v in zip("abcde", (0.0, 0.2, 0.4, 0.6, 1.0))})
    trimmed = ensemble.trimmed_mean(pool)
    assert trimmed["ZZA"] == pytest.approx(0.4) and trimmed["ZZB"] == pytest.approx(0.6)
    assert not np.allclose(trimmed, ensemble.simple_average(pool))
    with pytest.raises(optimise.NotAvailable):
        ensemble.trimmed_mean(_pool({"a": _w(1, 0, 0, 0, 0, 0), "b": _w(0, 1, 0, 0, 0, 0)}))


def test_every_ensemble_gives_whole_weights_or_says_why():
    pool = _pool({m.__name__: m(_context()) for m in (optimise.equal_weight, optimise.inverse_volatility, optimise.max_sharpe, optimise.minimum_variance)})
    results = {c.ensemble.name: c for c in ensemble.combine(pool)}
    assert len(results) == 7
    assert {n for n, c in results.items() if c.weights is None} == {"regime_conditional", "composite_score"}
    for c in results.values():
        if c.weights is not None:
            assert c.weights.sum() == pytest.approx(1.0) and (c.weights >= 0).all()


def test_no_candidate_within_the_limits_means_no_ensemble():
    results = ensemble.combine(ensemble.Pool(weights={}, tracking_error={}, ctx=_context()))
    assert all(c.weights is None and c.why_not == "no candidate is within every hard limit" for c in results)
