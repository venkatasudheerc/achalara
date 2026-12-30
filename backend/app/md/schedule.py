"""When market-data jobs run. Read by the worker, and by System status for
the next run time (the web process never runs them)."""
from datetime import datetime, time
from typing import Callable, List, NamedTuple
from zoneinfo import ZoneInfo

from apscheduler.triggers.combining import OrTrigger
from apscheduler.triggers.cron import CronTrigger

TIMEZONE = "America/New_York"


class MdJob(NamedTuple):
    id: str
    label: str
    trigger: Callable[[], object]


def _membership_trigger() -> CronTrigger:
    # The funds publish the previous session's holdings overnight; morning
    # runs on Tuesday to Saturday pick up Monday to Friday.
    return CronTrigger(day_of_week="tue-sat", hour=7, minute=0, timezone=TIMEZONE)


def _seed_trigger() -> CronTrigger:
    return CronTrigger(hour=6, minute=45, timezone=TIMEZONE)


def _identifiers_trigger() -> CronTrigger:
    # Before the market opens: new listings and ticker changes are in by then.
    return CronTrigger(hour=5, minute=0, timezone=TIMEZONE)


def _daily_closes_trigger() -> CronTrigger:
    # After the evening's last trade is settled; weekdays only.
    return CronTrigger(day_of_week="mon-fri", hour=20, minute=30, timezone=TIMEZONE)


def _adjusted_closes_trigger() -> CronTrigger:
    # After the day's closes as traded.
    return CronTrigger(day_of_week="mon-fri", hour=21, minute=0, timezone=TIMEZONE)


def _index_levels_trigger() -> OrTrigger:
    # The evening has the day; the source completes it overnight, so the
    # morning run reads it again.
    return OrTrigger(
        [
            CronTrigger(day_of_week="mon-fri", hour=21, minute=15, timezone=TIMEZONE),
            CronTrigger(day_of_week="tue-sat", hour=6, minute=15, timezone=TIMEZONE),
        ]
    )


def _india_levels_trigger() -> CronTrigger:
    # India closes at 3:30 PM IST and its levels are final by 4:30 PM; Sai chose 6 PM IST
    # (2026-11-08) for a wider margin, in case the source posts the final level late.
    # Weekdays, in India's own time zone, so US clock changes never move it: 7:30 AM
    # Eastern in winter, 8:30 AM in summer. It uses Yahoo only, so the quiet hours (which
    # keep the Webull key free for client screens) do not apply.
    return CronTrigger(day_of_week="mon-fri", hour=18, minute=0, timezone="Asia/Kolkata")


def _prune_trigger() -> CronTrigger:
    return CronTrigger(day_of_week="mon-fri", hour=21, minute=45, timezone=TIMEZONE)


def _refresh_returns_trigger() -> OrTrigger:
    # After the evening's prices and levels, and the morning's corrected levels.
    return OrTrigger(
        [
            CronTrigger(day_of_week="mon-fri", hour=21, minute=50, timezone=TIMEZONE),
            CronTrigger(day_of_week="tue-sat", hour=6, minute=30, timezone=TIMEZONE),
        ]
    )


def _macro_trigger() -> CronTrigger:
    # FRED, not Webull, so the quiet hours do not apply. Weekday evenings: the day's
    # releases (8:30 AM) and the day before's rates (posted in the afternoon) are in.
    return CronTrigger(day_of_week="mon-fri", hour=19, minute=0, timezone=TIMEZONE)


def _shiller_trigger() -> CronTrigger:
    # Shiller's file is updated about monthly; one page and one file, early in the month.
    return CronTrigger(day=6, hour=19, minute=15, timezone=TIMEZONE)


def in_quiet_hours(now: datetime) -> bool:
    """8:30 AM to 6:00 PM Eastern on weekdays: no md job that uses Webull then, since the
    client screens' live prices share the Webull key. Jobs on other sources may run."""
    local = now.astimezone(ZoneInfo(TIMEZONE))
    return local.weekday() < 5 and time(8, 30) <= local.time() < time(18, 0)


def _classification_trigger() -> CronTrigger:
    # After the evening jobs; Saturday's run also refreshes older profiles.
    return CronTrigger(hour=22, minute=30, timezone=TIMEZONE)


MD_JOBS: List[MdJob] = [
    MdJob("md_seed_holdings", "Market data: held securities", _seed_trigger),
    MdJob("md_index_membership", "Market data: index membership", _membership_trigger),
    MdJob("md_identifiers", "Market data: identifiers", _identifiers_trigger),
    MdJob("md_daily_closes", "Market data: daily closes", _daily_closes_trigger),
    MdJob(
        "md_adjusted_closes",
        "Market data: adjusted history",
        _adjusted_closes_trigger,
    ),
    MdJob("md_index_levels", "Market data: index levels (US)", _index_levels_trigger),
    MdJob(
        "md_index_levels_in",
        "Market data: index levels (India)",
        _india_levels_trigger,
    ),
    MdJob("md_prune_prices", "Market data: history limit", _prune_trigger),
    MdJob("md_refresh_returns", "Market data: return tables", _refresh_returns_trigger),
    MdJob("md_macro_series", "Market data: macro series", _macro_trigger),
    MdJob("md_shiller", "Market data: Shiller's S&P data", _shiller_trigger),
    MdJob(
        "md_classification",
        "Market data: sectors and industries",
        _classification_trigger,
    ),
]
