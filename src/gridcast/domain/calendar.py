"""Belgian calendar: public holidays, bridge days and Christmas school holidays.

Christmas school holidays follow the Flemish rule, which the French community
matches in practice: two weeks from the Monday of the week containing
25 December, or from the Monday after it when 25 December is on a weekend.
"""

from datetime import date, timedelta
from enum import StrEnum
from functools import lru_cache

SATURDAY = 5
CHRISTMAS_BREAK_DAYS = 14


class DayType(StrEnum):
    WORKDAY = "workday"
    WEEKEND = "weekend"
    HOLIDAY = "holiday"


def easter_sunday(year: int) -> date:
    """Gregorian Easter (anonymous Gregorian algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


@lru_cache
def public_holidays(year: int) -> frozenset[date]:
    """The ten Belgian public holidays."""
    easter = easter_sunday(year)
    return frozenset(
        {
            date(year, 1, 1),
            easter + timedelta(days=1),  # Easter Monday
            date(year, 5, 1),
            easter + timedelta(days=39),  # Ascension
            easter + timedelta(days=50),  # Whit Monday
            date(year, 7, 21),
            date(year, 8, 15),
            date(year, 11, 1),
            date(year, 11, 11),
            date(year, 12, 25),
        }
    )


def is_holiday(day: date) -> bool:
    return day in public_holidays(day.year)


def is_weekend(day: date) -> bool:
    return day.weekday() >= SATURDAY


def is_bridge_day(day: date) -> bool:
    """A working day squeezed between a public holiday and a weekend."""
    if is_weekend(day) or is_holiday(day):
        return False
    before, after = day - timedelta(days=1), day + timedelta(days=1)
    return (is_holiday(before) and is_weekend(after)) or (is_weekend(before) and is_holiday(after))


def christmas_break(year: int) -> tuple[date, date]:
    """First and last day of the Christmas school holidays starting in `year`."""
    christmas = date(year, 12, 25)
    weekday = christmas.weekday()
    if weekday >= SATURDAY:
        start = christmas + timedelta(days=7 - weekday)
    else:
        start = christmas - timedelta(days=weekday)
    return start, start + timedelta(days=CHRISTMAS_BREAK_DAYS - 1)


def is_christmas_break(day: date) -> bool:
    return any(
        first <= day <= last
        for first, last in (christmas_break(day.year - 1), christmas_break(day.year))
    )


def day_type(day: date) -> DayType:
    if is_holiday(day):
        return DayType.HOLIDAY
    if is_weekend(day):
        return DayType.WEEKEND
    return DayType.WORKDAY
