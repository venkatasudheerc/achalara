"""Publishing the engine's macro scores for Achalara's Research page.

Each weekday evening, after market data loads the macro series, a short run scores
the latest values with the engine's own rules (``macro_scores``), as known that day,
and keeps the result (``saa.macro_published``, one row a day). Achalara reads it
through the view ``saa.macro_page`` and only displays it: the rules stay the
engine's. Rows are kept per version of the rules (``macro_scores.RULES_VERSION``); the
view shows the latest version, so after a change of rules ``since`` scores the past
again under it, and the old version's rows stay on file. ``since`` fills in past month ends from what was known at each, so the
page has history from the start.

Read through market data's views made for the engine (``md.macro_value``), as the
engine's own login; nothing about clients.
"""
import json
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional

import pandas as pd
from sqlalchemy import text
from sqlalchemy.orm import Session

from saa import clock, macro_scores
from saa.models import MacroPublished

# The series the rules read, and how far back they look (the credit spread's 10-year
# median, and a year's change on top).
CODES = sorted(
    {"GDPC1", "PAYEMS", "UNRATE", "ICSA", "INDPRO", "PCEPILFE", "CPIAUCSL", "T10YIE", "DFF", "T10Y3M", "NFCI", "STLFSI4", "BAA10Y", "USREC"}
)
LOOK_BACK = timedelta(days=366 * 11)


class Known:
    """Market data's macro values as they were known on one day."""

    def __init__(self, db: Session, day: date):
        rows = db.execute(
            text(
                "select code, observed, value from md.macro_value "
                "where code = any(:codes) and observed <= :day and observed >= :since "
                "and known_from <= :day and (known_to is null or known_to >= :day)"
            ),
            {"codes": CODES, "day": day, "since": day - LOOK_BACK},
        ).all()
        self.frame = pd.DataFrame(rows, columns=["code", "observed", "value"])

    def macro_series(self, code: str) -> pd.Series:
        rows = self.frame[self.frame.code == code]
        return pd.Series(rows.value.astype(float).values, index=pd.to_datetime(rows.observed), name=code).sort_index()


def publish(db: Session, day: Optional[date] = None) -> MacroPublished:
    """Score the macro data as known on ``day`` (today by default) and keep it."""
    day = day or clock.today()
    scores = macro_scores.score_series(Known(db, day), day).as_dict()
    version = macro_scores.RULES_VERSION
    since, change = macro_scores.RULES_VERSIONS[version]
    scores["rules"] = {"version": version, "since": since, "change": change}
    row = db.get(MacroPublished, (day, version)) or MacroPublished(day=day, rules_version=version)
    row.scores = json.dumps(scores, sort_keys=True)
    row.published_at = datetime.now(timezone.utc)
    db.add(row)
    db.flush()
    return row


def month_ends(since: date, until: date) -> List[date]:
    return [d.date() for d in pd.date_range(since, until, freq="ME")]


def lines(row: MacroPublished) -> List[str]:
    scores = json.loads(row.scores)
    out = [f"Published the macro scores for {row.day}:"]
    for area, part in scores["areas"].items():
        out.append(f"  {area:10} {part['score']} ({part['word']})")
    return out
