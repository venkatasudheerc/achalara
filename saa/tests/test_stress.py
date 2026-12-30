"""The 2008 stress test: a fund with no price in a month has its weight spread."""
import numpy as np
import pandas as pd
import pytest

from saa import stress


def _months(values):
    index = pd.date_range("2007-10-31", periods=len(values["ZZA"]), freq="ME")
    return pd.DataFrame(values, index=index)


def test_a_fund_without_prices_has_its_weight_spread_that_month():
    months = _months({"ZZA": [-0.10, -0.10, 0.05], "ZZB": [0.0, 0.0, 0.0], "ZZNEW": [np.nan, np.nan, -0.20]})
    weights = pd.Series({"ZZA": 0.5, "ZZB": 0.25, "ZZNEW": 0.25})
    found = stress.run(weights, months)
    # first two months: ZZA two-thirds, ZZB one-third; the third: all three
    path = [-0.10 * 2 / 3, -0.10 * 2 / 3, 0.5 * 0.05 + 0.25 * -0.20]
    growth = np.cumprod(1 + np.array(path))
    assert found.fall == pytest.approx(growth.min() - 1)
    assert found.spread == {"ZZNEW": 2} and found.months == 3
    assert "ZZNEW 2 months" in found.said()


def test_only_the_stress_months_are_read():
    index = pd.date_range("2006-01-31", "2010-12-31", freq="ME")
    months = pd.DataFrame({"ZZA": -0.5}, index=index)
    months.loc[pd.Timestamp(stress.STRESS_FROM) : pd.Timestamp(stress.STRESS_TO), "ZZA"] = -0.01
    found = stress.run(pd.Series({"ZZA": 1.0}), months)
    assert found.months == 18
    assert found.fall == pytest.approx(0.99**18 - 1)


def test_no_prices_at_all_is_an_error():
    months = _months({"ZZA": [np.nan, np.nan]})
    with pytest.raises(ValueError):
        stress.run(pd.Series({"ZZA": 1.0}), months)
