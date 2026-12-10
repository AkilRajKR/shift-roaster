from calendar import isleap, monthrange
from datetime import date, timedelta

import pytest

from shiftsync.scheduling.calendar_utils import (
    add_months,
    is_weekend,
    monday_start,
    month_dates,
    month_info,
    validate_year_month,
)


def leap(y):  # independent Gregorian rule
    return y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)


@pytest.mark.parametrize("year", [1900, 2000, 2020, 2024, 2026, 2027, 2028, 2100, 9998])
def test_month_lengths_all_months(year):
    for m in range(1, 13):
        expected = [31, 29 if leap(year) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m - 1]
        ds = month_dates(year, m)
        assert len(ds) == expected == monthrange(year, m)[1]
        assert ds[0] == date(year, m, 1) and ds[-1] == date(year, m, expected)


def test_known_feb_lengths_and_leap_rule():
    assert len(month_dates(2027, 2)) == 28
    assert len(month_dates(2028, 2)) == 29
    assert len(month_dates(2000, 2)) == 29
    assert len(month_dates(2100, 2)) == 28
    assert len(month_dates(1900, 2)) == 28
    assert len(month_dates(2024, 2)) == 29
    assert month_info(2028, 2).is_leap and not month_info(2100, 2).is_leap
    assert all(isleap(y) == leap(y) for y in range(1900, 2500))


def test_31_and_30_day_months_are_not_odd_even():
    assert len(month_dates(2026, 7)) == len(month_dates(2026, 8)) == 31
    assert len(month_dates(2026, 12)) == len(month_dates(2026, 1)) == 31
    assert len(month_dates(2026, 9)) == 30


def test_invalid_input():
    with pytest.raises(ValueError):
        month_dates(2026, 13)
    with pytest.raises(ValueError):
        validate_year_month(1800, 1)
    with pytest.raises(ValueError):
        validate_year_month(10000, 1)


def test_weekend_counts_exact_for_every_month_of_many_years():
    for year in list(range(1900, 1910)) + list(range(2018, 2032)) + [2100, 2400, 9998]:
        for m in range(1, 13):
            info = month_info(year, m)
            brute = sum(1 for d in info.dates if d.weekday() in (5, 6))
            assert info.weekend_days == brute
            assert info.workdays == info.days - brute
            assert all(is_weekend(d) == (d.weekday() >= 5) for d in info.dates)


def test_week_blocks_use_real_mondays_and_4_5_6_blocks():
    sizes = set()
    for year in range(2015, 2035):
        for m in range(1, 13):
            info = month_info(year, m)
            sizes.add(len(info.weeks))
            covered = [d for w in info.weeks for d in w.dates]
            assert covered == list(info.dates)
            for w in info.weeks:
                assert w.monday.weekday() == 0
                assert all(monday_start(d) == w.monday for d in w.dates)
    assert {4, 5, 6} <= sizes or {5, 6} <= sizes
    assert min(sizes) >= 4 and max(sizes) <= 6


def test_june_2020_starts_monday_august_2020_has_six_blocks():
    june = month_info(2020, 6)
    assert june.first.weekday() == 0
    assert len(june.weeks) == 5  # computed, not hardcoded in production code
    aug = month_info(2020, 8)
    assert aug.first.weekday() == 5 and len(aug.weeks) == 6
    assert aug.weeks[0].is_partial and len(aug.weeks[0].dates) == 2


def test_year_boundary_and_add_months():
    assert add_months(2026, 12, 1) == (2027, 1)
    assert add_months(2027, 1, -1) == (2026, 12)
    assert add_months(2026, 1, 25) == (2028, 2)
    dec = month_info(2026, 12)
    assert dec.last == date(2026, 12, 31)
    assert (dec.last + timedelta(days=1)) == date(2027, 1, 1)


def test_gregorian_400_year_cycle():
    # the pattern of leap years / weekdays repeats exactly every 400 years
    for y in range(1900, 2000):
        assert isleap(y) == isleap(y + 400)
        assert date(y, 3, 1).weekday() == date(y + 400, 3, 1).weekday()
