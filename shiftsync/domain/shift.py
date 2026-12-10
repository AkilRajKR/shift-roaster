"""Shift definitions, status codes and actual (timezone-aware) work intervals."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from enum import Enum
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class Shift(str, Enum):
    S1 = "S1"
    S2 = "S2"
    S3 = "S3"

    @property
    def idx(self) -> int:
        return SHIFT_ORDER.index(self)

    def next(self) -> Shift:
        """Next shift in the cyclic order S1 -> S2 -> S3 -> S1."""
        return SHIFT_ORDER[(self.idx + 1) % 3]

    def prev(self) -> Shift:
        return SHIFT_ORDER[(self.idx - 1) % 3]


SHIFT_ORDER: tuple[Shift, ...] = (Shift.S1, Shift.S2, Shift.S3)
ALL_SHIFTS: frozenset[Shift] = frozenset(SHIFT_ORDER)


@dataclass(frozen=True)
class ShiftDef:
    shift: Shift
    label: str
    start: time
    end: time
    ends_next_day: bool

    @property
    def text(self) -> str:
        nxt = " (+1 day)" if self.ends_next_day else ""
        return f"{self.start:%H:%M}-{self.end:%H:%M}{nxt}"


SHIFT_DEFS: dict[Shift, ShiftDef] = {
    Shift.S1: ShiftDef(Shift.S1, "General", time(9, 0), time(18, 15), False),
    Shift.S2: ShiftDef(Shift.S2, "Evening", time(15, 15), time(0, 30), True),
    Shift.S3: ShiftDef(Shift.S3, "Night", time(0, 15), time(9, 30), False),
}

# Cell status codes -------------------------------------------------------
WO = "WO"  # weekly off (Saturday/Sunday)
LV = "LV"  # approved leave
NA = "NA"  # not employed / inactive on that date
XO = "XO"  # approved exception off (Friday S2 exemption under strict weekend policy)
S2A = "S2A"  # approved Friday alternate S2 (ends before midnight)
WORK_CODES = frozenset({"S1", "S2", "S3", S2A})
ALL_CODES = frozenset({"S1", "S2", "S3", WO, LV, NA, XO, S2A})
OTHER_CODES = frozenset({LV, NA, XO})

CODE_LABELS = {
    "S1": "S1 General",
    "S2": "S2 Evening",
    "S3": "S3 Night",
    S2A: "S2A Friday alternate evening",
    WO: "Weekly off",
    LV: "Approved leave",
    NA: "Not employed / inactive",
    XO: "Approved exception off",
}


def shift_of_code(code: str) -> Shift | None:
    if code in ("S1", "S2", "S3"):
        return Shift(code)
    if code == S2A:
        return Shift.S2
    return None


@lru_cache(maxsize=16)
def get_tz(name: str) -> tzinfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        if name == "Asia/Kolkata":  # offline fallback when no tz database is installed
            return timezone(timedelta(hours=5, minutes=30), "IST")
        raise


def interval_for(d: date, code: str, tz: tzinfo, alt_end: time = time(23, 45)) -> tuple[datetime, datetime] | None:
    """Actual start/end of the work interval that STARTS on local date ``d``."""
    if code == "S1":
        return _mk(d, time(9, 0), d, time(18, 15), tz)
    if code == "S2":
        return _mk(d, time(15, 15), d + timedelta(days=1), time(0, 30), tz)
    if code == S2A:
        return _mk(d, time(15, 15), d, alt_end, tz)
    if code == "S3":
        return _mk(d, time(0, 15), d, time(9, 30), tz)
    return None


def nominal_hours(code: str, alt_end: time = time(23, 45)) -> float:
    """Clock length of one shift in hours: S1/S2/S3 = 9.25 h, S2A = 15:15 to ``alt_end``. Not DST-adjusted."""
    if code in ("S1", "S2", "S3"):
        d = SHIFT_DEFS[Shift(code)]
        start, end = d.start, d.end
        mins = (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)
        return (mins + (1440 if d.ends_next_day else 0)) / 60.0
    if code == S2A:
        return ((alt_end.hour * 60 + alt_end.minute) - (15 * 60 + 15)) / 60.0
    return 0.0


def saturday_tail_hours(d: date, code: str) -> float:
    """Part of a Friday S2 that falls after midnight, i.e. on Saturday (00:00-00:30 = 0.5 h)."""
    if code == "S2" and d.weekday() == 4:
        end = SHIFT_DEFS[Shift.S2].end
        return (end.hour * 60 + end.minute) / 60.0
    return 0.0


def _mk(d1: date, t1: time, d2: date, t2: time, tz: tzinfo) -> tuple[datetime, datetime]:
    return datetime.combine(d1, t1, tzinfo=tz), datetime.combine(d2, t2, tzinfo=tz)


def elapsed_hours(start: datetime, end: datetime) -> float:
    """Elapsed hours using absolute time (correct across DST and midnight)."""
    return (end.astimezone(UTC) - start.astimezone(UTC)).total_seconds() / 3600.0
