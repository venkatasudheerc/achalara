"""The engine's macro scores, as it publishes them for the Research page.

The portfolio engine (``saa/``) scores the macro data with its own rules and
publishes the result to the view ``saa.macro_page``; Achalara only displays it and
never works a score out. Read in a read-only transaction. Achalara must work
without the engine: when the view is missing (the engine is not set up) or empty,
or cannot be read, this answers "not published" and nothing else changes.
"""
import json
import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, text

from app.config import settings

logger = logging.getLogger(__name__)

AREAS = ("growth", "inflation", "policy", "conditions")
_engine = None


def _connection():
    global _engine
    if _engine is None:
        options = {}
        if settings.database_url.startswith("postgresql"):
            options = {"connect_args": {"options": "-c default_transaction_read_only=on"}}
        _engine = create_engine(settings.database_url, pool_pre_ping=True, **options)
    return _engine.connect()


def _rows() -> List[Any]:
    with _connection() as conn:
        return conn.execute(text("select day, scores, published_at from saa.macro_page order by day")).all()


def _since(points: List[Any]) -> Optional[Any]:
    """The first day of the latest run of the same value (a signal or a score)."""
    if not points:
        return None
    last = points[-1][1]
    start = points[-1][0]
    for day, value in reversed(points):
        if value != last:
            break
        start = day
    return start


def _at_or_before(history: List[Dict[str, Any]], day) -> Optional[Dict[str, Any]]:
    found = [p for p in history if p["day"] <= day]
    return found[-1] if found else None


def _month_ends(history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row a month, the last on file in it (the latest day is the last of its own month).
    Past years were published once a month and the evening run adds one a weekday, so ranking
    every row would let the recent months outweigh the years before them."""
    last: Dict[Any, Dict[str, Any]] = {}
    for p in history:
        last[(p["day"].year, p["day"].month)] = p
    return list(last.values())


def _compare(history: List[Dict[str, Any]], latest_day) -> Dict[str, Any]:
    """Display figures from the days the engine published: no score is worked out here."""
    out: Dict[str, Any] = {"history": history, "month_ago": None, "year_ago": None, "percentile": None, "signal_since": None}
    if not history:
        return out
    month = _at_or_before(history, latest_day - timedelta(days=28))
    year = _at_or_before(history, latest_day - timedelta(days=365))
    out["month_ago"] = month["value"] if month else None
    out["year_ago"] = year["value"] if year else None
    latest = history[-1]["value"]
    window = [p["value"] for p in _month_ends(history) if p["value"] is not None and p["day"] >= latest_day - timedelta(days=3653)]
    if latest is not None and len(window) >= 24:
        out["percentile"] = round(100 * sum(1 for v in window if v <= latest) / len(window))
    out["signal_since"] = _since([(p["day"], p["signal"]) for p in history if p["signal"] is not None])
    return out


def _counts(indicators: List[Dict[str, Any]]) -> Dict[str, int]:
    signals = [i["signal"] for i in indicators]
    return {"plus": signals.count(1), "zero": signals.count(0), "minus": signals.count(-1)}


def latest_day() -> Optional[date]:
    """The latest day the engine published, or None when nothing is published, the engine is
    not set up, or its view cannot be read (System status says nothing then)."""
    try:
        rows = _rows()
    except Exception as exc:  # noqa: BLE001
        logger.info("The engine's macro page could not be read: %s", type(exc).__name__)
        return None
    return rows[-1].day if rows else None


def published() -> Optional[Dict[str, Any]]:
    """The latest published scores and the history of every day published, or None."""
    try:
        rows = _rows()
    except Exception as exc:  # noqa: BLE001  (no engine, or its view cannot be read)
        logger.info("The engine's macro page could not be read: %s", type(exc).__name__)
        return None
    if not rows:
        return None
    days = [(r.day, json.loads(r.scores), r.published_at) for r in rows]
    day, latest, published_at = days[-1]
    indicator_history: Dict[str, List[Dict[str, Any]]] = {}
    history = []
    for each_day, scores, _ in days:
        history.append({"day": each_day, **{a: scores["areas"][a]["score"] for a in AREAS}})
        for area in AREAS:
            for indicator in scores["areas"][area]["indicators"]:
                indicator_history.setdefault(indicator["indicator"], []).append(
                    {"day": each_day, "value": indicator["value"], "signal": indicator["signal"]}
                )
    recession = latest.get("facts", {}).get("nber_recession_latest_month") or {}
    area_since = {a: _since([(d["day"], d[a]) for d in history]) for a in AREAS}
    return {
        "published": True,
        "day": day,
        "published_at": published_at,
        "known_by": latest["known_by"],
        "areas": [
            {
                "area": area,
                "score": latest["areas"][area]["score"],
                "word": latest["areas"][area].get("word"),
                "score_since": area_since[area],
                **_counts(latest["areas"][area]["indicators"]),
                "indicators": [
                    {**indicator, **_compare(indicator_history.get(indicator["indicator"], []), day)}
                    for indicator in latest["areas"][area]["indicators"]
                ],
            }
            for area in AREAS
        ],
        "recession_month": recession.get("month"),
        "in_recession": recession.get("in_recession"),
        # The version of the engine's rules these scores follow; rows published before versions
        # were kept carry none and are version 1.
        "rules_version": (latest.get("rules") or {}).get("version", 1),
        "rules_since": (latest.get("rules") or {}).get("since"),
        "rules_change": (latest.get("rules") or {}).get("change"),
        "history": history,
    }
