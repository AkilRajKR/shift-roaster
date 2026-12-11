"""Employee domain object (normalized from the uploaded workbook, in-memory only)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from .shift import ALL_SHIFTS, Shift


def norm_key(text: str) -> str:
    """Normalized comparison key: collapse whitespace, casefold."""
    return re.sub(r"\s+", " ", str(text)).strip().casefold()


def date_ranges(dates: Iterable[date]) -> list[tuple[date, date]]:
    """Collapse a set of dates into consecutive (first, last) ranges."""
    out: list[tuple[date, date]] = []
    for d in sorted(set(dates)):
        if out and d - out[-1][1] == timedelta(days=1):
            out[-1] = (out[-1][0], d)
        else:
            out.append((d, d))
    return out


def format_date_ranges(dates: Iterable[date]) -> str:
    """'2026-12-08..2026-12-10; 2026-12-20' - the format the importer reads back."""
    return "; ".join(a.isoformat() if a == b else f"{a.isoformat()}..{b.isoformat()}" for a, b in date_ranges(dates))


@dataclass(frozen=True)
class Employee:
    employee_id: str
    name: str
    team: str
    location: str
    allowed_shifts: frozenset[Shift] = ALL_SHIFTS
    fixed_shift: Shift | None = None
    start_date: date | None = None
    end_date: date | None = None
    active: bool = True
    leave_dates: frozenset[date] = field(default_factory=frozenset)
    source: str = ""  # e.g. "Employees!row 7"
    id_generated: bool = False
    phone: str = ""

    @property
    def eligible_shifts(self) -> frozenset[Shift]:
        if self.fixed_shift is not None:
            return frozenset({self.fixed_shift})
        return self.allowed_shifts

    @property
    def has_restrictions(self) -> bool:
        return (
            self.fixed_shift is not None
            or self.allowed_shifts != ALL_SHIFTS
            or not self.active
            or self.start_date is not None
            or self.end_date is not None
            or bool(self.leave_dates)
        )

    def employed_on(self, d: date) -> bool:
        if not self.active:
            return False
        if self.start_date and d < self.start_date:
            return False
        return not (self.end_date and d > self.end_date)

    def available_on(self, d: date) -> bool:
        """Employed and not on approved leave (weekend handling is done by the caller)."""
        return self.employed_on(d) and d not in self.leave_dates

    @property
    def group_key(self) -> tuple[str, str]:
        return (norm_key(self.team), norm_key(self.location))

    def sort_key(self) -> tuple[str, str, str, str]:
        return (norm_key(self.team), norm_key(self.location), self.employee_id, norm_key(self.name))
