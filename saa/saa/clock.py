"""The engine's day is New York's.

Its markets and its data run on Eastern time, while the container's clock is UTC: the
evening run at 00:45 UTC is still the day before in New York, so ``date.today()``
would file Friday's scores under Saturday. Every default day in the engine comes from
here.
"""
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

NEW_YORK = ZoneInfo("America/New_York")


def today(now: Optional[datetime] = None) -> date:
    """The day in New York, now or at ``now`` (a time with a zone)."""
    return (now or datetime.now(NEW_YORK)).astimezone(NEW_YORK).date()
