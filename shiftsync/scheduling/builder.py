"""Turns weekly shift choices into per-day status codes. Shared by every strategy (never by the validator)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta

from ..domain.employee import Employee
from ..domain.policies import FridayMode, SchedulingPolicy, WeekendPolicy
from ..domain.shift import LV, NA, S2A, WO, XO, Shift
from .calendar_utils import is_weekend, monday_start


def friday_code(shift: Shift, policy: SchedulingPolicy) -> str:
    """Status code for a Friday worked on ``shift`` under the selected weekend policy."""
    if shift == Shift.S2 and policy.weekend_policy == WeekendPolicy.STRICT_CALENDAR:
        if policy.friday_mode == FridayMode.ALTERNATE:
            return S2A
        if policy.friday_mode == FridayMode.EXEMPT:
            return XO
    return shift.value


def day_code(emp: Employee, d: date, week_shift: Shift | None, policy: SchedulingPolicy) -> str:
    if is_weekend(d):
        return WO
    if not emp.employed_on(d):
        return NA
    if d in emp.leave_dates:
        return LV
    if week_shift is None:
        raise ValueError(f"{emp.employee_id}: no weekly shift for week of {monday_start(d)}")
    if d.weekday() == 4:
        return friday_code(week_shift, policy)
    return week_shift.value


def working_dates_in_week(emp: Employee, dates_of_week: tuple[date, ...]) -> list[date]:
    return [d for d in dates_of_week if not is_weekend(d) and emp.available_on(d)]


def build_codes(
    emp: Employee,
    dates: tuple[date, ...],
    week_shifts: Mapping[date, Shift],
    policy: SchedulingPolicy,
) -> tuple[str, ...]:
    return tuple(day_code(emp, d, week_shifts.get(monday_start(d)), policy) for d in dates)


def week_dates(monday: date) -> tuple[date, ...]:
    return tuple(monday + timedelta(days=i) for i in range(7))
