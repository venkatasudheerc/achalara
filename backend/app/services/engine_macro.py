"""The engine's macro scores, as it publishes them for the Research page.

The portfolio engine (``saa/``) scores the macro data with its own rules and
publishes the result to the view ``saa.macro_page``; Achalara only displays it and
never works a score out. Read in a read-only transaction. Achalara must work
without the engine: when the view is missing (the engine is not set up) or empty,
or cannot be read, this answers "not published" and nothing else changes.
"""
import json
import logging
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
                "indicators": [
                    {**indicator, "history": indicator_history.get(indicator["indicator"], [])}
                    for indicator in latest["areas"][area]["indicators"]
                ],
            }
            for area in AREAS
        ],
        "recession_month": recession.get("month"),
        "in_recession": recession.get("in_recession"),
        "history": history,
    }
