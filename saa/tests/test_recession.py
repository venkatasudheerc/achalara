"""The recession test: only what was known each month, invented data throughout."""
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from saa import recession as r

M = r.parse_month


def test_months_and_their_ends():
    assert r.label(M("2026-12")) == "2026-12"
    assert r.month_end(M("2024-02")) == date(2024, 2, 29)
    assert r.month(date(2026, 1, 31)) == M("2026-01")


def test_a_value_is_read_as_it_was_known_on_the_day():
    rows = [
        ("X", date(2020, 1, 15), 1.0, date(2020, 2, 1), date(2020, 2, 28)),
        ("X", date(2020, 1, 15), 1.5, date(2020, 3, 1), None),  # revised on 1 March
        ("X", date(2020, 2, 15), 2.0, date(2020, 3, 1), None),
    ]
    v = r.Vintages(rows)
    assert v.monthly(date(2020, 2, 10)) == {M("2020-01"): 1.0}
    assert v.monthly(date(2020, 3, 10)) == {M("2020-01"): 1.5, M("2020-02"): 2.0}
    # Before the first vintage, each value as first stored; nothing observed after the day.
    assert v.monthly(date(2020, 1, 20)) == {M("2020-01"): 1.0}
    assert v.before_vintages() == date(2020, 2, 1)


def test_a_month_averages_its_days():
    rows = [("X", date(2020, 1, d), float(d), date(2020, 2, 1), None) for d in (2, 3, 6)]
    assert r.Vintages(rows).monthly(date(2020, 3, 1)) == {M("2020-01"): pytest.approx(11 / 3)}


def test_the_nber_months_are_known_only_once_announced():
    # The 2007-09 recession: peak December 2007 called on 1 December 2008, trough June 2009 in September 2010.
    assert M("2008-01") not in r.nber_recession_months(date(2008, 11, 30))
    called = r.nber_recession_months(date(2008, 12, 31))
    assert {M("2008-01"), M("2008-12")} <= called and M("2007-12") not in called  # every month since the peak
    assert M("2009-07") in r.nber_recession_months(date(2010, 9, 1))  # the trough not yet called
    done = r.nber_recession_months(date(2010, 9, 30))
    assert M("2009-06") in done and M("2009-07") not in done


def test_a_recent_month_is_never_read_as_calm():
    now = M("2010-12")
    ys = r.labels({M("2010-06")}, now, [M("2008-01"), M("2009-06"), M("2009-11"), M("2010-03")])
    assert ys[M("2009-06")] == 1 and ys[M("2009-11")] == 1  # a known recession month ahead: 1
    assert ys[M("2008-01")] == 0  # all 12 months at least LAG before now, no recession: 0
    assert M("2010-03") in ys  # its window holds the recession month
    calm = r.labels(set(), now, [M("2008-12"), M("2009-01")])
    assert calm == {M("2008-12"): 0}  # 2009-01's window ends 2010-01, under 12 months ago: left out


def test_recessions_read_the_vintages_once_they_exist_and_the_nber_before():
    usrec = r.Vintages([("USREC", date(2011, 1, 1), 0.0, date(2015, 1, 1), None), ("USREC", date(2020, 3, 1), 1.0, date(2020, 6, 8), None)])
    known = r.Recessions(usrec)
    assert M("2008-06") in known.known(date(2012, 1, 1))  # before 2015: the NBER's announcements
    assert known.known(date(2020, 6, 30)) == {M("2020-03")}  # after: the vintage


def test_the_probit_finds_an_invented_relationship():
    rng = np.random.default_rng(1)
    x = rng.normal(size=4000)
    y = (rng.random(4000) < r.stats.norm.cdf(-0.5 - 0.8 * x)).astype(float)
    X = np.column_stack([np.ones_like(x), x])
    model = r.fit_probit(X, y, hac=True)
    assert model.beta == pytest.approx([-0.5, -0.8], abs=0.08)
    assert model.cov.shape == (2, 2) and np.all(np.diag(model.cov) > 0)


def test_the_scores():
    p, y = np.array([0.9, 0.1]), np.array([1.0, 0.0])
    assert r.brier(p, y) == pytest.approx(0.01)
    assert r.log_loss(p, y) == pytest.approx(-np.log(0.9))
    assert r.log_loss(np.array([0.0]), np.array([1.0])) == pytest.approx(-np.log(r.CLIP))


def _invented(spread, recession_months, start="1990-01"):
    """A spread and USREC with every value known a month after it."""
    n = len(spread)
    usrec = [("USREC", r.month_end(M(start) + i).replace(day=1), 1.0 if M(start) + i in recession_months else 0.0,
              r.month_end(M(start) + i) + timedelta(days=30), None) for i in range(n)]
    rows = [("T10Y3M", r.month_end(M(start) + i).replace(day=15), float(v), r.month_end(M(start) + i), None) for i, v in enumerate(spread)]
    return r.Data({"T10Y3M": r.Vintages(rows)}, r.Recessions(r.Vintages(usrec)), r.month_end(M(start) + n - 1))


def _cycle(years=30, start="1990-01"):
    rng = np.random.default_rng(3)
    spread, recessions = [], set()
    for i in range(years * 12):
        phase = i % 96  # an invented cycle: the spread falls, a recession follows a year later
        spread.append(2.0 - 3.0 * (phase >= 60 and phase < 78) + rng.normal(0, 0.2))
        if 78 <= phase < 86:
            recessions.add(M(start) + i)
    return spread, recessions


def test_each_estimate_uses_nothing_after_its_month():
    spread, recessions = _cycle()
    month = M("2010-06")
    before = r.walk(_invented(spread, recessions), ("T10Y3M",), month, month)
    # What only became known later: every later value, a revision of an earlier one, and a
    # recession in the estimate's own month announced after it.
    later = _invented(spread[: month - M("1990-01") + 1] + [9.0] * (len(spread) - (month - M("1990-01") + 1)), recessions | {month})
    revised = list(zip(later.inputs["T10Y3M"].day, later.inputs["T10Y3M"].value))
    rows = [("T10Y3M", date.fromordinal(int(d)), float(v), date.fromordinal(int(d)), None) for d, v in revised]
    rows.append(("T10Y3M", date(2005, 3, 20), 50.0, date(2011, 1, 1), None))
    later.inputs["T10Y3M"] = r.Vintages(rows)
    after = r.walk(later, ("T10Y3M",), month, month)
    assert before.estimate[month] == pytest.approx(after.estimate[month])
    assert before.baseline[month] == after.baseline[month]


def test_the_baseline_is_the_rate_known_then_and_the_model_beats_it_on_an_invented_cycle():
    spread, recessions = _cycle()
    data = _invented(spread, recessions)
    path = r.walk(data, ("T10Y3M",), M("2000-01"), M("2016-12"))
    known, X, y = r.training(data, ("T10Y3M",), M("2005-01"))
    assert path.baseline[M("2005-01")] == pytest.approx(y.mean())
    happened = r.outcomes(data, sorted(path.estimate))
    ms = [m for m in sorted(path.estimate) if m in happened]
    p = np.array([path.estimate[m] for m in ms])
    base = np.array([path.baseline[m] for m in ms])
    yy = np.array([happened[m] for m in ms], dtype=float)
    assert r.brier(p, yy) < r.brier(base, yy)


def test_warnings_misses_and_runs():
    assert r.runs([1, 2, 3, 5, 6, 9], [True, True, False, True, True, True]) == [(1, 2), (5, 6), (9, 9)]
    path = r.Path(("T10Y3M",), {M("2005-01"): 0.4, M("2005-02"): 0.5, M("2006-06"): 0.35, M("2007-01"): 0.1})
    happened = {M("2005-01"): 0, M("2005-02"): 0, M("2006-06"): 1, M("2007-01"): 1}
    found = r.alarms(path, happened)
    assert found[0][:2] == (M("2005-01"), M("2005-02")) and found[0][3] == "false alarm"
    assert found[1][3] == "a recession followed"
    unknown = r.alarms(r.Path(("T10Y3M",), {M("2026-11"): 0.5}), {})
    assert unknown[0][3] == "not yet known"


def test_the_chance_bands_count_their_separate_spells():
    p = np.array([0.3, 0.32, 0.05, 0.31])
    y = np.array([1.0, 0.0, 0.0, 1.0])
    months = np.array([10, 11, 12, 20])
    band = next(b for b in r.calibration(p, y, months) if b[0] == 0.2)
    assert band[2] == 3 and band[4] == pytest.approx(2 / 3) and band[5] == 2


def test_it_only_reads_and_is_no_command_of_a_run():
    source = Path(r.__file__).read_text()
    for word in ("insert ", "update ", "delete ", "create ", ".add(", ".commit("):
        assert word not in source.lower(), word
    assert "md.macro_value" in source
    main = (Path(r.__file__).parent / "__main__.py").read_text()
    assert "recession" not in main
