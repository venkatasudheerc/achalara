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
