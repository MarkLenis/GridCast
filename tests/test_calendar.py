from datetime import date

import pytest

from gridcast.domain.calendar import (
    DayType,
    christmas_break,
    day_type,
    easter_sunday,
    is_bridge_day,
    is_christmas_break,
    public_holidays,
)


@pytest.mark.parametrize(
    "easter",
    [date(2019, 4, 21), date(2024, 3, 31), date(2025, 4, 20), date(2026, 4, 5), date(2038, 4, 25)],
)
def test_easter_sunday(easter: date) -> None:
    assert easter_sunday(easter.year) == easter


def test_public_holidays_2026() -> None:
    holidays = public_holidays(2026)
    assert len(holidays) == 10
    assert {date(2026, 4, 6), date(2026, 5, 14), date(2026, 5, 25)} <= holidays
    assert {date(2026, 7, 21), date(2026, 11, 11), date(2026, 12, 25)} <= holidays


@pytest.mark.parametrize(
    ("day", "bridge"),
    [
        (date(2026, 5, 15), True),  # Friday after Ascension
        (date(2025, 11, 10), True),  # Monday before Armistice on Tuesday
        (date(2026, 5, 14), False),  # the holiday itself
        (date(2026, 5, 16), False),  # weekend
        (date(2026, 5, 22), False),  # ordinary Friday
        (date(2026, 11, 10), False),  # Armistice on Wednesday
    ],
)
def test_bridge_day(day: date, bridge: bool) -> None:
    assert is_bridge_day(day) is bridge


# Flemish dates published on vlaanderen.be; 2022 is the Sunday case.
@pytest.mark.parametrize(
    ("year", "first", "last"),
    [
        (2022, date(2022, 12, 26), date(2023, 1, 8)),
        (2023, date(2023, 12, 25), date(2024, 1, 7)),
        (2024, date(2024, 12, 23), date(2025, 1, 5)),
        (2025, date(2025, 12, 22), date(2026, 1, 4)),
        (2026, date(2026, 12, 21), date(2027, 1, 3)),
        (2027, date(2027, 12, 27), date(2028, 1, 9)),
        (2028, date(2028, 12, 25), date(2029, 1, 7)),
        (2029, date(2029, 12, 24), date(2030, 1, 6)),
    ],
)
def test_christmas_break(year: int, first: date, last: date) -> None:
    assert christmas_break(year) == (first, last)


@pytest.mark.parametrize(
    ("day", "inside"),
    [
        (date(2026, 12, 20), False),
        (date(2026, 12, 21), True),
        (date(2027, 1, 3), True),
        (date(2027, 1, 4), False),
        (date(2026, 7, 1), False),
    ],
)
def test_is_christmas_break(day: date, inside: bool) -> None:
    assert is_christmas_break(day) is inside


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 12, 25), DayType.HOLIDAY),
        (date(2026, 11, 1), DayType.HOLIDAY),  # holiday on a Sunday
        (date(2026, 12, 26), DayType.WEEKEND),
        (date(2026, 12, 8), DayType.WORKDAY),
    ],
)
def test_day_type(day: date, expected: DayType) -> None:
    assert day_type(day) is expected
