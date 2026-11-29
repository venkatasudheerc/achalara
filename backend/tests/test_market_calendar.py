"""The exchange's holidays, and the rebuild's calendar beyond the benchmark's closes."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models.perf import DailyPrice
from app.services.price_history_service import CALENDAR_SYMBOL, SOURCE, PriceHistoryService
from app.utils.market_calendar import is_market_day, market_holidays


# The NYSE's published holidays (nyse.com/trade/hours-calendars).
PUBLISHED = {
    2026: ["01-01", "01-19", "02-16", "04-03", "05-25", "06-19", "07-03", "09-07", "11-26", "12-25"],
    2027: ["01-01", "01-18", "02-15", "03-26", "05-31", "06-18", "07-05", "09-06", "11-25", "12-24"],
    # 1 January 2028 is a Saturday: no New Year's Day holiday is taken.
    2028: ["01-17", "02-21", "04-14", "05-29", "06-19", "07-04", "09-04", "11-23", "12-25"],
}


@pytest.mark.parametrize("year", sorted(PUBLISHED))
def test_the_holidays_of_a_year_as_the_exchange_publishes_them(year):
    assert market_holidays(year) == {date.fromisoformat(f"{year}-{d}") for d in PUBLISHED[year]}


def test_an_early_close_is_a_market_day():
    assert is_market_day(date(2026, 11, 27))  # the day after Thanksgiving, 1:00 p.m.
    assert is_market_day(date(2026, 12, 24))  # Christmas Eve, 1:00 p.m.


def test_a_weekend_holiday_moves_to_the_nearest_weekday():
    holidays = market_holidays(2027)
    assert date(2027, 6, 18) in holidays  # Juneteenth on a Saturday: the Friday
    assert date(2027, 7, 5) in holidays  # Independence Day on a Sunday: the Monday
    assert date(2027, 12, 24) in holidays  # Christmas on a Saturday: the Friday
    assert date(2027, 3, 26) in holidays  # Good Friday


def test_new_years_day_on_a_saturday_is_not_taken():
    assert date(2021, 12, 31) not in market_holidays(2021)
    assert not any(d.month == 1 and d.day < 3 for d in market_holidays(2022))
    assert date(2022, 6, 20) in market_holidays(2022)  # Juneteenth's first year, on a Sunday


def test_a_market_day():
    assert not is_market_day(date(2026, 11, 26))  # Thanksgiving
    assert not is_market_day(date(2026, 11, 28))  # a Saturday
    assert is_market_day(date(2026, 11, 27))  # the day after Thanksgiving
    assert is_market_day(date(2026, 11, 25))


def _close(db, day):
    db.add(DailyPrice(symbol=CALENDAR_SYMBOL, source=SOURCE, price_date=day, close=Decimal("100")))


def test_beyond_the_benchmarks_closes_a_holiday_is_not_a_day(db):
    # The benchmark's closes stop before Thanksgiving's week.
    day = date(2026, 11, 16)
    while day <= date(2026, 11, 20):
        _close(db, day)
        day += timedelta(days=1)
    db.flush()

    days = PriceHistoryService(db).market_days(date(2026, 11, 16), date(2026, 11, 30))

    assert days == [
        date(2026, 11, 16), date(2026, 11, 17), date(2026, 11, 18), date(2026, 11, 19),
        date(2026, 11, 20), date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25),
        date(2026, 11, 27), date(2026, 11, 30),
    ]


def test_with_no_closes_at_all_the_calendar_is_weekdays_less_holidays(db):
    days = PriceHistoryService(db).market_days(date(2026, 12, 21), date(2027, 1, 4))

    assert date(2026, 12, 25) not in days
    assert date(2027, 1, 1) not in days
    assert days[0] == date(2026, 12, 21) and days[-1] == date(2027, 1, 4)
    assert len(days) == 9  # 21-24 and 28-31 December, 4 January
