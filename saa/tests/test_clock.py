"""The engine's day is New York's, not the container's UTC one."""
from datetime import date, datetime, timezone
from pathlib import Path

from saa import clock


def test_the_evening_run_at_00_45_utc_is_still_the_day_before_in_new_york():
    winter = datetime(2026, 12, 26, 0, 45, tzinfo=timezone.utc)  # Friday 7:45 PM Eastern
    summer = datetime(2026, 7, 4, 0, 45, tzinfo=timezone.utc)  # Friday 8:45 PM Eastern
    assert clock.today(winter) == date(2026, 12, 25)
    assert clock.today(summer) == date(2026, 7, 3)
    assert clock.today(datetime(2026, 12, 26, 5, 0, tzinfo=timezone.utc)) == date(2026, 12, 26)  # midnight Eastern


def test_a_month_ending_on_a_weekday_keeps_its_last_evening():
    # Thursday 31 December 2026, 7:45 PM Eastern: the run belongs to December, not January.
    assert clock.today(datetime(2027, 1, 1, 0, 45, tzinfo=timezone.utc)) == date(2026, 12, 31)


def test_no_default_day_comes_from_the_container_clock():
    package = Path(clock.__file__).parent
    for path in package.glob("*.py"):
        if path.name != "clock.py":
            assert "date.today()" not in path.read_text(), path.name
