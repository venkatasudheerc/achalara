"""Research's Economy page: the engine's published macro scores, shown as published."""
import json
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from app.services import engine_macro


def _scores(growth):
    indicator = {
        "indicator": "payrolls", "describes": "jobs added a month, last 3 months", "value": 47.0, "unit": "k",
        "observed": "2026-11-01", "how": "invented", "signal": -1, "rule": "+1 at or above 150; -1 at or below 50; else 0",
    }
    areas = {a: {"score": None, "word": None, "indicators": []} for a in engine_macro.AREAS}
    areas["growth"] = {"score": growth, "word": "mixed", "indicators": [indicator]}
    return json.dumps({"known_by": "2026-12-28", "areas": areas, "facts": {"nber_recession_latest_month": {"month": "2026-11-01", "in_recession": False}}})


def test_with_nothing_published_the_page_says_so(client):
    # The autouse no_engine_page fixture: nothing published, as before the engine's first run.
    body = client.get("/api/v1/research/economy").json()
    assert body["published"] is False and body["areas"] == [] and body["history"] == []
    assert any("not a forecast" in n for n in body["notes"])


def test_the_latest_day_and_every_days_history_as_published(client, monkeypatch):
    rows = [
        SimpleNamespace(day=date(2026, 11, 30), scores=_scores(0.4), published_at=datetime(2026, 12, 1, tzinfo=timezone.utc)),
        SimpleNamespace(day=date(2026, 12, 28), scores=_scores(0.2), published_at=datetime(2026, 12, 29, tzinfo=timezone.utc)),
    ]
    monkeypatch.setattr(engine_macro, "_rows", lambda: rows)
    body = client.get("/api/v1/research/economy").json()
    assert body["published"] is True and body["day"] == "2026-12-28" and body["known_by"] == "2026-12-28"
    growth = next(a for a in body["areas"] if a["area"] == "growth")
    assert growth["score"] == 0.2 and growth["word"] == "mixed"
    assert [p["day"] for p in growth["indicators"][0]["history"]] == ["2026-11-30", "2026-12-28"]
    assert [d["growth"] for d in body["history"]] == [0.4, 0.2]
    assert body["in_recession"] is False and body["recession_month"] == "2026-11-01"


def test_an_unreadable_view_is_not_published(client, monkeypatch):
    def broken():
        raise RuntimeError("no engine")

    monkeypatch.setattr(engine_macro, "_rows", broken)
    assert client.get("/api/v1/research/economy").json()["published"] is False


def _scores_at(value, signal):
    indicator = {
        "indicator": "payrolls", "describes": "invented", "value": value, "unit": "k", "observed": "2026-11-01",
        "how": "invented", "signal": signal, "rule": "invented", "plus_at": 150.0, "minus_at": 50.0, "up": True,
    }
    areas = {a: {"score": None, "word": None, "indicators": []} for a in engine_macro.AREAS}
    areas["growth"] = {"score": float(signal), "word": "mixed", "indicators": [indicator]}
    return json.dumps({"known_by": "2026-12-28", "areas": areas, "facts": {}})


def test_the_table_compares_with_a_month_and_a_year_ago_from_what_was_published(client, monkeypatch):
    # 36 month ends: values 1..36, the signal 0 until the last 3, which are +1.
    rows = []
    for n in range(36):
        year, month = 2024 + n // 12, 1 + n % 12
        day = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
        rows.append(SimpleNamespace(day=day, scores=_scores_at(float(n + 1), 1 if n >= 33 else 0), published_at=None))
    monkeypatch.setattr(engine_macro, "_rows", lambda: rows)
    growth = next(a for a in client.get("/api/v1/research/economy").json()["areas"] if a["area"] == "growth")
    payrolls = growth["indicators"][0]
    assert payrolls["month_ago"] == 35.0 and payrolls["year_ago"] == 24.0
    assert payrolls["percentile"] == 100  # the highest of the 36 on file
    assert payrolls["signal_since"] == rows[33].day.isoformat()
    assert growth["score_since"] == rows[33].day.isoformat()
    assert (growth["plus"], growth["zero"], growth["minus"]) == (1, 0, 0)


def test_too_short_a_history_gives_no_percentile(client, monkeypatch):
    rows = [SimpleNamespace(day=date(2026, 12, 28), scores=_scores_at(47.0, -1), published_at=None)]
    monkeypatch.setattr(engine_macro, "_rows", lambda: rows)
    payrolls = client.get("/api/v1/research/economy").json()["areas"][0]["indicators"][0]
    assert payrolls["percentile"] is None and payrolls["month_ago"] is None and payrolls["year_ago"] is None
    assert payrolls["signal_since"] == "2026-12-28"


def test_the_page_says_which_version_of_the_rules_it_shows(client, monkeypatch):
    v2 = json.loads(_scores(0.2))
    v2["rules"] = {"version": 2, "since": "2026-12-30", "change": "an invented change of rule"}
    rows = [SimpleNamespace(day=date(2026, 12, 28), scores=json.dumps(v2), published_at=datetime(2026, 12, 30, tzinfo=timezone.utc))]
    monkeypatch.setattr(engine_macro, "_rows", lambda: rows)
    body = client.get("/api/v1/research/economy").json()
    assert (body["rules_version"], body["rules_since"], body["rules_change"]) == (2, "2026-12-30", "an invented change of rule")
    # Scores published before versions were kept are version 1.
    monkeypatch.setattr(engine_macro, "_rows", lambda: [SimpleNamespace(day=date(2026, 12, 28), scores=_scores(0.2),
                                                                         published_at=datetime(2026, 12, 29, tzinfo=timezone.utc))])
    body = client.get("/api/v1/research/economy").json()
    assert body["rules_version"] == 1 and body["rules_since"] is None
