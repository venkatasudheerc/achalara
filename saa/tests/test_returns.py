"""Expected returns by each method, on invented inputs whose answers are known."""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from saa import returns
from saa.frame import Inputs
from saa.models import PolicyAsset, PolicyBenchmark, Run
from saa.policy import Rules

AS_OF = date(2026, 12, 24)


def _inputs(daily, macro_rows, assets, benchmark):
    rules = Rules(
        "zz",
        1,
        "someone",
        [PolicyAsset(code=c, name=c, group="other", symbol=s) for c, s in assets],
        [PolicyBenchmark(symbol=s, weight=w) for s, w in benchmark],
        [],
    )
    macro = pd.DataFrame(macro_rows, columns=["code", "observed", "value", "known_from"])
    return Inputs(Run(id="zz", as_of=AS_OF), rules, daily, macro)


def _daily(columns, years=15, seed=2):
    days = pd.bdate_range(end=AS_OF, periods=252 * years)
    rng = np.random.default_rng(seed)
    return pd.DataFrame(rng.normal(0.0003, 0.008, size=(len(days), len(columns))), index=days, columns=columns)


RATES = [
    ("DGS3MO", date(2026, 12, 22), 4.0, AS_OF),
    ("T10YIE", date(2026, 12, 22), 2.0, AS_OF),
    ("DGS5", date(2026, 12, 22), 4.2, AS_OF),
    ("DGS10", date(2026, 12, 22), 4.6, AS_OF),
]


def test_a_bond_yield_is_read_at_its_maturity():
    inputs = _inputs(_daily(["ZZB", "ZZC"]), RATES, [("intermediate_treasuries", "ZZB"), ("cash", "ZZC")], [("ZZB", 1)])
    methods = returns.Methods(inputs)
    assert methods.bond_yield("intermediate_treasuries", "ZZB").value == pytest.approx(0.044)
    assert methods.bond_yield("cash", "ZZC").value == pytest.approx(0.04)
    missing = methods.bond_yield("gold", "ZZG")
    assert missing.value is None and missing.why == "no yield on file for this class"


def test_the_historical_premium_adds_todays_cash_rate():
    daily = _daily(["ZZS", "ZZC"])
    inputs = _inputs(daily, RATES, [("us_large_cap", "ZZS"), ("cash", "ZZC")], [("ZZS", 1)])
    found = returns.Methods(inputs).historical_premium("us_large_cap", "ZZS")
    from saa import risk

    months = inputs.monthly
    expected = risk.annual_return(months.ZZS) - risk.annual_return(months.ZZC) + 0.04
    assert found.value == pytest.approx(expected)
    short = _inputs(daily.iloc[-252 * 5 :], RATES, [("us_large_cap", "ZZS"), ("cash", "ZZC")], [("ZZS", 1)])
    assert returns.Methods(short).historical_premium("us_large_cap", "ZZS").value is None


def _shiller(cape_now=40.0):
    months = pd.date_range("1960-01-01", "2026-11-01", freq="MS")
    rows = []
    for i, m in enumerate(months):
        rows += [
            ("SHILLER_P", m.date(), 100.0, AS_OF),
            ("SHILLER_D", m.date(), 2.0, AS_OF),
            ("SHILLER_E", m.date(), 5.0 * 1.02 ** (i / 12), AS_OF),  # real growth of 2% a year
            ("SHILLER_CPI", m.date(), 100.0, AS_OF),
            ("SHILLER_CAPE", m.date(), 20.0 if m.date() < date(2026, 11, 1) else cape_now, AS_OF),
        ]
    return rows


def test_cape_and_the_building_block_for_us_large_cap_only():
    inputs = _inputs(_daily(["ZZS", "ZZC"]), RATES + _shiller(), [("us_large_cap", "ZZS"), ("cash", "ZZC")], [("ZZS", 1)])
    methods = returns.Methods(inputs)
    assert methods.cape("us_large_cap", "ZZS").value == pytest.approx(1 / 40 + 0.02)
    block = methods.building_block("us_large_cap", "ZZS").value
    assert block == pytest.approx(0.02 + 0.02 + 0.02 + (20 / 40) ** 0.1 - 1, abs=1e-6)
    assert methods.cape("us_small_cap", "ZZX").value is None


def test_the_equilibrium_of_a_one_fund_benchmark_is_cash_plus_its_risk():
    daily = _daily(["ZZS", "ZZC"])
    inputs = _inputs(daily, RATES, [("us_large_cap", "ZZS"), ("cash", "ZZC")], [("ZZS", 1)])
    implied = returns.Methods(inputs).equilibrium_all()
    from saa import risk

    variance = risk.covariance(inputs.common(["ZZS", "ZZC"])).loc["ZZS", "ZZS"]
    assert implied["ZZS"].value == pytest.approx(0.04 + returns.RISK_AVERSION * variance)


def test_the_blend_averages_only_the_methods_that_ran():
    found = returns.ClassReturns("zz", "zz", "ZZ")
    found.estimates = {"a": returns.Estimate(0.04), "b": returns.Estimate(None, "none"), "c": returns.Estimate(0.06)}
    assert found.blend == pytest.approx(0.05)
    assert returns.ClassReturns("zz", "zz", "ZZ").blend is None


def test_every_method_says_how_it_works():
    inputs = _inputs(_daily(["ZZS", "ZZC"]), RATES + _shiller(), [("us_large_cap", "ZZS"), ("cash", "ZZC")], [("ZZS", 1)])
    results = returns.estimate(inputs)
    assert {name for r in results for name in r.estimates} == set(returns.METHODS)
    assert all(e.why for r in results for e in r.estimates.values())


def test_a_funds_own_yield_comes_first_and_the_survey_says_how_close():
    rows = RATES + [
        ("FUND_YTM_ZZB", date(2026, 12, 24), 4.9, AS_OF),
        ("SURVEY_BLK_US_GOVERNMENT_ALL_MATURITIES", date(2026, 9, 30), 5.51, AS_OF),
        ("SURVEY_BLK_GLOBAL_EX_US_TREASURIES_HEDGED", date(2026, 9, 30), 5.34, AS_OF),
    ]
    inputs = _inputs(_daily(["ZZB", "ZZW"]), rows, [("intermediate_treasuries", "ZZB"), ("intl_sovereigns", "ZZW")], [("ZZB", 1)])
    methods = returns.Methods(inputs)
    own = methods.bond_yield("intermediate_treasuries", "ZZB")
    assert own.value == pytest.approx(0.049) and "own yield" in own.why
    assert methods.survey("intermediate_treasuries", "ZZB").value == pytest.approx(0.0551)
    near = methods.survey("intl_sovereigns", "ZZW")
    assert near.value == pytest.approx(0.0534) and "near: hedged" in near.why
    assert methods.survey("gold", "ZZG").value is None
