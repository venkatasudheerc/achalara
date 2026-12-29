"""Research's Economy page: the engine's published macro scores, shown as published."""
import json
from datetime import date, datetime, timezone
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
