"""The macro scores: each rule's direction, and the figures, on invented series."""
from datetime import date

import pandas as pd
import pytest

from saa import macro_scores
from saa.frame import Inputs
from saa.macro_scores import RULES, Rule
from saa.models import Run
from saa.policy import Rules

KNOWN_BY = date(2026, 12, 28)


def _inputs(series):
    rows = []
    for code, values in series.items():
        for day, value in values.items():
            rows.append((code, day, value, KNOWN_BY))
    macro = pd.DataFrame(rows, columns=["code", "observed", "value", "known_from"])
    return Inputs(Run(id="zz", as_of=KNOWN_BY, known_by=KNOWN_BY), Rules("zz", 1, "someone", [], [], []), pd.DataFrame(), macro)


def _monthly(start, values):
    return {d.date(): v for d, v in zip(pd.date_range(start, periods=len(values), freq="MS"), values)}


def test_a_rule_reads_its_own_direction():
    up = Rule("zz", "growth", "zz", lambda s: None, 2.5, 1.0, "pct")
    assert [up.signal(v) for v in (3.0, 2.5, 2.0, 1.0, 0.0)] == [1, 1, 0, -1, -1]
    down = Rule("zz", "growth", "zz", lambda s: None, 0.1, 0.5, "pp", up=False)
    assert [down.signal(v) for v in (0.0, 0.1, 0.3, 0.5, 0.9)] == [1, 1, 0, -1, -1]
    curve = next(r for r in RULES if r.code == "curve_10y_3m")
    assert [curve.signal(v) for v in (-0.5, 0.0, 0.5)] == [1, 1, 0]  # inverted reads as tight, never easy
    assert curve.said == "+1 at or below 0.0; -1 never; else 0"


def test_yearly_changes_and_sahms_rule_from_invented_series():
    cpi = _monthly("2025-01-01", [100 + i * 0.3 for i in range(23)])  # 0.3 a month
    unrate = _monthly("2025-01-01", [4.0] * 20 + [4.4, 4.7, 4.9])
    payems = _monthly("2025-01-01", [150000 + 30 * i for i in range(23)])  # 30,000 jobs a month
    scores = macro_scores.score(_inputs({"CPIAUCSL": cpi, "UNRATE": unrate, "PAYEMS": payems}))
    found = {s.rule.code: s for s in scores.signals}
    assert found["cpi"].figure.value == pytest.approx((106.6 / 103.0 - 1) * 100)
    assert found["unemployment_rise"].figure.value == pytest.approx((4.4 + 4.7 + 4.9) / 3 - 4.0)
    assert found["unemployment_rise"].signal == -1
    assert found["payrolls"].figure.value == pytest.approx(30) and found["payrolls"].signal == -1


def test_an_indicator_with_no_series_is_left_out_of_its_area():
    scores = macro_scores.score(_inputs({"T10YIE": {date(2026, 12, 24): 2.8}}))
    found = {s.rule.code: s for s in scores.signals}
    assert found["breakeven_10y"].signal == 1 and found["cpi"].signal is None
    assert scores.area("inflation") == 1.0 and scores.area("growth") is None
    payload = scores.as_dict()
    assert payload["areas"]["inflation"]["indicators"][2]["indicator"] == "breakeven_10y"
    assert payload["known_by"] == "2026-12-28"


def test_each_area_score_has_its_word():
    assert macro_scores.word("growth", 0.5) == "strong" and macro_scores.word("growth", 0.2) == "mixed"
    assert macro_scores.word("inflation", -0.67) == "cool" and macro_scores.word("policy", 0.0) == "neutral"
    assert macro_scores.word("conditions", -0.5) == "loose" and macro_scores.word("conditions", None) is None


def _weekly(weeks, value_at, last=date(2026, 12, 25)):
    """``weeks`` weekly readings ending on ``last``, the k-th (oldest first) given by ``value_at(k)``."""
    days = pd.date_range(end=pd.Timestamp(last), periods=weeks, freq="7D")
    return {d.date(): value_at(k) for k, d in enumerate(days)}


def _nfci(series):
    found = {s.rule.code: s for s in macro_scores.score(_inputs({"NFCI": series})).signals}
    return found["financial_conditions"]


# Invented weekly readings: four values in equal shares (quartiles at -0.6 and -0.4, median -0.5),
# so the spread is 0.2 / 1.349, and the latest reading sets the gap.
def _quartered(latest):
    pattern = [-0.7, -0.6, -0.4, -0.3]
    return _weekly(520, lambda k: latest if k == 519 else pattern[k % 4])


def _gap_for(z):
    """The latest reading whose gap from the median is ``z`` spreads."""
    return -0.5 + z * (0.2 / 1.349)


def test_the_chicago_fed_index_is_read_against_its_ten_year_norm():
    rule = next(r for r in RULES if r.code == "financial_conditions")
    assert (rule.plus_at, rule.minus_at, rule.unit, rule.up) == (1.25, -0.5, "spread", True)
    s = _nfci(_quartered(_gap_for(2.0)))
    ten = pd.Series(list(_quartered(_gap_for(2.0)).values()))
    q1, q3 = ten.quantile(0.25), ten.quantile(0.75)
    assert s.figure.value == pytest.approx((_gap_for(2.0) - ten.median()) / ((q3 - q1) / 1.349))
    assert s.signal == 1 and "interquartile range / 1.349" in s.figure.said


def test_the_cut_offs_are_exact():
    rule = next(r for r in RULES if r.code == "financial_conditions")
    assert [rule.signal(v) for v in (1.25, 1.2499, 0.0, -0.4999, -0.5, -2.0)] == [1, 0, 0, 0, -1, -1]


def test_no_signal_under_520_weekly_readings():
    full = _weekly(520, lambda k: (-0.7, -0.6, -0.4, -0.3)[k % 4])
    assert _nfci(full).signal is not None
    short = dict(list(full.items())[1:])  # 519 readings
    found = _nfci(short)
    assert found.figure is None and found.signal is None


def test_a_zero_interquartile_range_gives_no_signal_not_an_error():
    flat = _weekly(520, lambda k: -0.5 if k < 519 else -0.1)  # every reading alike but the last
    found = _nfci(flat)
    assert found.figure is None and found.signal is None


def test_the_other_conditions_rules_are_unchanged():
    rules = {r.code: r for r in RULES}
    assert (rules["financial_stress"].plus_at, rules["financial_stress"].minus_at) == (1.0, -0.5)
    assert (rules["credit_spread"].plus_at, rules["credit_spread"].minus_at) == (1.0, -0.3)
    assert macro_scores.RULES_VERSION == 2 and set(macro_scores.RULES_VERSIONS) == {1, 2}


def _steady(start, months, yearly=0.0304):
    """Prices rising steadily at ``yearly`` a year, one reading a month."""
    days = pd.date_range(start, periods=months, freq="MS")
    return {d.date(): 100 * (1 + yearly) ** (k / 12) for k, d in enumerate(days)}


def _cpi_until(values, last):
    kept = {d: v for d, v in values.items() if d <= last}
    found = {s.rule.code: s for s in macro_scores.score(_inputs({"CPIAUCSL": kept})).signals}
    return found["cpi"]


def test_a_missing_month_never_turns_a_year_into_thirteen_months():
    # Invented prices, October 2025 never published (as the CPI's was not).
    prices = _steady("2024-01-01", 36)
    del prices[date(2025, 10, 1)]
    for month in (date(2025, 11, 1), date(2026, 3, 1), date(2026, 9, 1), date(2026, 11, 1)):
        assert _cpi_until(prices, month).figure.value == pytest.approx(3.04, abs=1e-9), month
    # October 2026 has no October 2025 to compare with: no figure and no signal, nothing estimated.
    october = _cpi_until(prices, date(2026, 10, 1))
    assert october.figure is None and october.signal is None


def test_averages_need_their_own_calendar_months():
    jobs = {d.date(): 150000 + 100 * k for k, d in enumerate(pd.date_range("2025-01-01", periods=23, freq="MS"))}
    rate = {d.date(): 4.0 for d in pd.date_range("2025-01-01", periods=23, freq="MS")}
    for series in (jobs, rate):
        del series[date(2026, 8, 1)]  # three months before the latest (November 2026)
    found = {s.rule.code: s for s in macro_scores.score(_inputs({"PAYEMS": jobs, "UNRATE": rate})).signals}
    assert found["payrolls"].figure is None  # its change over 3 months needs August
    assert found["unemployment_rise"].figure.value == pytest.approx(0.0)  # Sep-Nov are all there
    del rate[date(2026, 10, 1)]  # now the latest 3-month average lacks a month
    found = {s.rule.code: s for s in macro_scores.score(_inputs({"UNRATE": rate})).signals}
    assert found["unemployment_rise"].figure is None


def test_a_missing_week_of_jobless_claims_gives_no_four_week_average():
    weeks = pd.date_range(end="2026-12-19", periods=60, freq="7D")
    claims = {d.date(): 220000.0 for d in weeks}
    assert {s.rule.code: s for s in macro_scores.score(_inputs({"ICSA": claims})).signals}["jobless_claims"].figure.value == 0
    del claims[weeks[-2].date()]
    found = {s.rule.code: s for s in macro_scores.score(_inputs({"ICSA": claims})).signals}["jobless_claims"]
    assert found.figure is None and found.signal is None
