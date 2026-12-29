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
