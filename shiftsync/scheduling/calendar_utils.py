"""Gregorian month/week arithmetic. Everything is derived from real dates (no hardcoded day tables)."""

from __future__ import annotations

from calendar import isleap, monthrange
from dataclasses import dataclass
from datetime import date, timedelta

MIN_YEAR = 1900
MAX_YEAR = 9998


def validate_year_month(year: int, month: int) -> None:
    if not (1 <= month <= 12):
        raise ValueError(f"Invalid month: {month}")
    if not (MIN_YEAR <= year <= MAX_YEAR):
        raise ValueError(f"Year {year} outside supported range {MIN_YEAR}-{MAX_YEAR}")


def month_dates(year: int, month: int) -> tuple[date, ...]:
    validate_year_month(year, month)
    days = monthrange(year, month)[1]
    return tuple(date(year, month, d) for d in range(1, days + 1))


def monday_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def is_weekend(d: date) -> bool:
    return d.weekday() >= 5


def week_index(monday: date, anchor_monday: date) -> int:
    """Whole weeks between two Mondays (may be negative)."""
    return (monday - anchor_monday).days // 7


@dataclass(frozen=True)
class WeekBlock:
    monday: date
    dates: tuple[date, ...]  # dates of this Monday-Sunday week that fall inside the month

    @property
    def is_partial(self) -> bool:
        return len(self.dates) < 7


@dataclass(frozen=True)
class MonthInfo:
    year: int
    month: int
    dates: tuple[date, ...]
    weeks: tuple[WeekBlock, ...]
    is_leap: bool

    @property
    def first(self) -> date:
        return self.dates[0]

    @property
    def last(self) -> date:
        return self.dates[-1]

    @property
    def days(self) -> int:
        return len(self.dates)

    @property
    def weekend_days(self) -> int:
        return sum(1 for d in self.dates if is_weekend(d))

    @property
    def workdays(self) -> int:
        return self.days - self.weekend_days

    @property
    def label(self) -> str:
        return f"{self.first:%B %Y}"

    @property
    def first_monday(self) -> date:
        return self.weeks[0].monday


def month_info(year: int, month: int) -> MonthInfo:
    dates = month_dates(year, month)
    blocks: dict[date, list[date]] = {}
    for d in dates:
        blocks.setdefault(monday_start(d), []).append(d)
    weeks = tuple(WeekBlock(m, tuple(ds)) for m, ds in sorted(blocks.items()))
    return MonthInfo(year, month, dates, weeks, isleap(year))


def add_months(year: int, month: int, delta: int) -> tuple[int, int]:
    idx = year * 12 + (month - 1) + delta
    return idx // 12, idx % 12 + 1
