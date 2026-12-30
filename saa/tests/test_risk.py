"""Risk figures, on invented returns whose answers are known."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from saa import risk
from saa.frame import common_months, monthly


def _months(columns, n=60, seed=1):
    rng = np.random.default_rng(seed)
    index = pd.date_range("2020-01-31", periods=n, freq="ME")
    return pd.DataFrame(rng.normal(0.005, 0.03, size=(n, len(columns))), index=index, columns=columns)


def test_monthly_returns_chain_days_and_skip_a_part_month():
    days = pd.bdate_range("2026-01-01", "2026-03-31")
    daily = pd.DataFrame({"ZZA": 0.01, "ZZB": 0.01}, index=days)
    daily.loc[daily.index < "2026-02-11", "ZZB"] = np.nan  # launched mid-February
    months = monthly(daily, date(2026, 3, 31))
    january = len(days[days.month == 1])
    assert months.loc["2026-01-31", "ZZA"] == pytest.approx(1.01**january - 1)
    assert np.isnan(months.loc["2026-02-28", "ZZB"])  # a part month does not count
    assert common_months(months, ["ZZA", "ZZB"]).index.strftime("%Y-%m").tolist() == ["2026-03"]
    assert monthly(daily, date(2026, 3, 30)).index[-1] == pd.Timestamp("2026-02-28")



def test_a_finished_month_counts_when_as_of_falls_on_a_weekend():
    # Friday 30 October 2026 is October's last weekday; as of the Saturday or Sunday after it,
    # October is finished and counts, as it does as of the Friday.
    days = pd.bdate_range("2026-09-01", "2026-10-30")
    daily = pd.DataFrame({"ZZA": 0.01}, index=days)
    for as_of in (date(2026, 10, 30), date(2026, 10, 31), date(2026, 11, 1)):
        assert monthly(daily, as_of).index[-1] == pd.Timestamp("2026-10-31"), as_of
    assert monthly(daily, date(2026, 10, 29)).index[-1] == pd.Timestamp("2026-09-30")  # not finished

def test_a_portfolio_against_itself_has_no_tracking_error():
    months = _months(["ZZA", "ZZB", "ZZC"])
    weights = pd.Series({"ZZA": 0.5, "ZZB": 0.5})
    figures = risk.report(weights, months, benchmark=weights).figures
    assert figures["tracking_error"] == pytest.approx(0.0, abs=1e-12)
    assert figures["effective_assets"] == pytest.approx(2.0)


def test_volatility_and_return_follow_their_definitions():
    months = _months(["ZZA", "ZZB"])
    weights = pd.Series({"ZZA": 1.0})
    figures = risk.report(weights, months).figures
    assert figures["volatility"] == pytest.approx(months.ZZA.std(ddof=1) * np.sqrt(12))
    growth = (1 + months.ZZA).prod()
    assert figures["return"] == pytest.approx(growth ** (12 / 60) - 1)
    assert figures["effective_assets"] == pytest.approx(1.0)
    assert figures["diversification_ratio"] == pytest.approx(1.0)


def test_the_deepest_fall_is_from_a_high():
    returns = pd.Series([0.10, -0.20, 0.05, -0.10, 0.30])
    # 1.10 → 0.88 → 0.924 → 0.8316: from the high of 1.10, a fall of 24.4%
    assert risk.max_drawdown(returns) == pytest.approx(0.8316 / 1.10 - 1)
    assert risk.max_drawdown(pd.Series([0.01, 0.02])) == 0.0


def test_value_at_risk_and_shortfall_read_the_worst_months():
    months = pd.DataFrame({"ZZA": np.linspace(-0.10, 0.09, 20)}, index=pd.date_range("2020-01-31", periods=20, freq="ME"))
    figures = risk.report(pd.Series({"ZZA": 1.0}), months).figures
    assert figures["var_95"] == pytest.approx(np.quantile(months.ZZA, 0.05))
    assert figures["cvar_95"] <= figures["var_95"]


def test_shrinking_pulls_the_estimate_toward_a_simpler_one():
    months = _months(list("ABCDEFGH"), n=30)
    shrunk, plain = risk.covariance(months), risk.covariance(months, shrink=False)
    off = ~np.eye(8, dtype=bool)
    assert np.abs(shrunk.to_numpy()[off]).mean() < np.abs(plain.to_numpy()[off]).mean()
    assert np.all(np.linalg.eigvalsh(shrunk.to_numpy()) > 0)


def test_weights_must_be_whole_and_on_known_funds():
    months = _months(["ZZA", "ZZB"])
    with pytest.raises(ValueError, match="add up"):
        risk.report(pd.Series({"ZZA": 0.5}), months)
    with pytest.raises(ValueError, match="not in the data"):
        risk.report(pd.Series({"ZZX": 1.0}), months)


def test_every_figure_has_its_definition():
    months = _months(["ZZA", "ZZB", "ZZC"])
    figures = risk.report(pd.Series({"ZZA": 0.6, "ZZB": 0.4}), months, benchmark=pd.Series({"ZZA": 1.0}), cash="ZZC").figures
    assert set(figures) <= set(risk.DEFINITIONS)
    assert {"sharpe", "sortino", "tracking_error"} <= set(figures)
