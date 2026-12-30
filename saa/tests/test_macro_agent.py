"""The macro agent's answer is checked against what it was given."""
import copy

from saa import macro_agent

FIGURES = {
    "known_by": "2026-12-28",
    "areas": {
        "growth": {
            "score": 0.2,
            "indicators": [
                {"indicator": "payrolls", "describes": "jobs added a month, last 3 months", "value": 47.0, "unit": "k",
                 "observed": "2026-11-01", "how": "x", "signal": -1, "rule": "+1 at or above 150; -1 at or below 50; else 0"},
                {"indicator": "real_gdp", "describes": "real GDP growth over a year", "value": 2.2834, "unit": "pct",
                 "observed": "2026-07-01", "how": "x", "signal": 0, "rule": "+1 at or above 2.5; -1 at or below 1.0; else 0"},
            ],
        },
        "inflation": {"score": 0.667, "indicators": [
            {"indicator": "core_pce", "describes": "core PCE inflation over a year", "value": 3.4112, "unit": "pct",
             "observed": "2026-11-01", "how": "x", "signal": 1, "rule": "+1 at or above 3.0; -1 at or below 2.0; else 0"}]},
        "policy": {"score": None, "indicators": []},
        "conditions": {"score": -0.667, "indicators": []},
    },
    "facts": {},
}

GOOD = {
    "regime": "late_cycle",
    "confidence": "medium",
    "runner_up": "expansion",
    "areas": {
        "growth": {"score": 0.2, "reading": "Hiring is weak while output holds near trend."},
        "inflation": {"score": 0.667, "reading": "Core inflation is well above target."},
        "policy": {"score": None, "reading": "No policy figures on file."},
        "conditions": {"score": -0.667, "reading": "Financial conditions are loose."},
    },
    "figures_relied_on": [{"indicator": "payrolls", "value": 47.0}, {"indicator": "core_pce", "value": 3.41}],
    "narrative": "Hiring slowed to 47 thousand a month by November 2026 (2026-11-01), while core inflation is 3.41%, "
    "above the 3.0 line. Growth in the second quarter, Q2, was 2.28%.",
}


def test_a_faithful_answer_passes():
    assert macro_agent.check(GOOD, FIGURES) == []


def test_a_changed_score_a_figure_not_given_and_a_made_up_number_are_each_caught():
    bad = copy.deepcopy(GOOD)
    bad["areas"]["growth"]["score"] = 0.4
    bad["figures_relied_on"].append({"indicator": "gdp_nowcast", "value": 1.9})
    bad["figures_relied_on"][1]["value"] = 3.6
    bad["narrative"] += " Markets expect 4.5% next year."
    problems = macro_agent.check(bad, FIGURES)
    assert "growth: score 0.4 is not code's 0.2" in problems
    assert "quotes 'gdp_nowcast', which it was not given" in problems
    assert "quotes core_pce as 3.6, given 3.4112" in problems
    assert "the narrative says 4.5, a figure it was not given" in problems


def test_a_runner_up_that_is_the_regime_and_an_unknown_regime_are_refused():
    bad = copy.deepcopy(GOOD)
    bad["runner_up"] = "late_cycle"
    assert "the runner-up is the regime itself" in macro_agent.check(bad, FIGURES)
    bad["regime"] = "stagflation"
    assert any(p.startswith("regime 'stagflation'") for p in macro_agent.check(bad, FIGURES))


def test_the_schema_fixes_the_shape():
    schema = macro_agent.SCHEMA
    assert schema["properties"]["regime"]["enum"] == ["expansion", "late_cycle", "recession", "recovery"]
    assert schema["additionalProperties"] is False
    assert set(schema["properties"]["areas"]["required"]) == {"growth", "inflation", "policy", "conditions"}
