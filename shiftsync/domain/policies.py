"""Scheduling policy, coverage rules and rotation history (all in-memory value objects)."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from enum import Enum

from .shift import SHIFT_ORDER, Shift


class WeekendPolicy(str, Enum):
    STRICT_CALENDAR = "STRICT_CALENDAR"  # no worked interval touches Sat 00:00 - Mon 00:00
    ROSTER_DATE = "ROSTER_DATE"  # Sat/Sun cells are WO; Friday S2 may end Saturday 00:30


class FridayMode(str, Enum):
    NONE = "NONE"  # no Friday S2 allowed under strict policy (S2 weeks become infeasible)
    ALTERNATE = "ALTERNATE"  # approved alternate Friday evening timing (S2A, ends before midnight)
    EXEMPT = "EXEMPT"  # approved exemption: Friday off (XO) for evening-week employees


class RotationMode(str, Enum):
    STRICT_CYCLE = "STRICT_CYCLE"
    FLEXIBLE_FAIR = "FLEXIBLE_FAIR"


class AnchorStrategy(str, Enum):
    ABSOLUTE = "ABSOLUTE"  # fixed global Monday anchor (continuity)
    BASE_MONDAY = "BASE_MONDAY"  # Monday of the planning month's first week (initial priority)


class PoolBy(str, Enum):
    TEAM_LOCATION = "TEAM_LOCATION"
    TEAM = "TEAM"


class Strategy(str, Enum):
    AUTO = "AUTO"
    ROUND_ROBIN = "ROUND_ROBIN"
    CP_SAT = "CP_SAT"


DEFAULT_ANCHOR = date(2020, 1, 6)  # a Monday


@dataclass(frozen=True)
class SchedulingPolicy:
    weekend_policy: WeekendPolicy | None = None  # must be chosen explicitly
    acknowledge_roster_date_carryover: bool = False
    friday_mode: FridayMode = FridayMode.NONE
    friday_alt_end: time = time(23, 45)
    rotation_mode: RotationMode = RotationMode.FLEXIBLE_FAIR
    overflow_shift: Shift = Shift.S3
    anchor_strategy: AnchorStrategy = AnchorStrategy.ABSOLUTE
    anchor_date: date = DEFAULT_ANCHOR
    pool_by: PoolBy = PoolBy.TEAM_LOCATION
    min_rest_hours: float | None = 11.0  # organisational default, NOT a statutory claim
    max_weekly_hours: float | None = None
    timezone: str = "Asia/Kolkata"
    repeat_exceptions: frozenset[str] = frozenset()  # employee IDs allowed to repeat a shift
    strategy: Strategy = Strategy.AUTO
    solver_time_limit_s: float = 30.0
    deterministic: bool = True
    seed: int = 20240101

    def with_(self, **kw) -> SchedulingPolicy:
        return replace(self, **kw)

    def problems(self) -> list[str]:
        out: list[str] = []
        if self.weekend_policy is None:
            out.append("Choose a weekend policy (strict calendar weekend or roster-date weekend) before generating.")
        if self.weekend_policy == WeekendPolicy.ROSTER_DATE and not self.acknowledge_roster_date_carryover:
            out.append(
                "Roster-date weekend policy lets Friday S2 end at 00:30 on Saturday; "
                "you must acknowledge this carry-over before generating."
            )
        if self.anchor_date.weekday() != 0:
            out.append("Rotation anchor date must be a Monday.")
        if self.min_rest_hours is not None and self.min_rest_hours < 0:
            out.append("Minimum rest hours cannot be negative.")
        if self.solver_time_limit_s <= 0:
            out.append("Solver time limit must be positive.")
        return out

    def to_rows(self) -> list[tuple[str, str]]:
        return [
            ("weekend_policy", self.weekend_policy.value if self.weekend_policy else ""),
            ("acknowledge_roster_date_carryover", "Yes" if self.acknowledge_roster_date_carryover else "No"),
            ("friday_mode", self.friday_mode.value),
            ("friday_alt_end", self.friday_alt_end.strftime("%H:%M")),
            ("rotation_mode", self.rotation_mode.value),
            ("overflow_shift", self.overflow_shift.value),
            ("anchor_strategy", self.anchor_strategy.value),
            ("anchor_date", self.anchor_date.isoformat()),
            ("pool_by", self.pool_by.value),
            ("min_rest_hours", "" if self.min_rest_hours is None else f"{self.min_rest_hours:g}"),
            ("max_weekly_hours", "" if self.max_weekly_hours is None else f"{self.max_weekly_hours:g}"),
            ("timezone", self.timezone),
            ("repeat_exceptions", ", ".join(sorted(self.repeat_exceptions))),
            ("strategy", self.strategy.value),
        ]


# ---------------------------------------------------------------- coverage
@dataclass(frozen=True)
class CoverageRule:
    team: str
    location: str | None = None  # None -> applies to every location of the team
    week_start: date | None = None
    on_date: date | None = None
    target: tuple[int | None, int | None, int | None] = (None, None, None)  # S1,S2,S3
    minimum: tuple[int | None, int | None, int | None] = (None, None, None)
    maximum: tuple[int | None, int | None, int | None] = (None, None, None)
    source: str = ""


@dataclass(frozen=True)
class CoverageSpec:
    """Resolved coverage requirement for one group on one date. None = unspecified."""

    target: tuple[int | None, int | None, int | None]
    minimum: tuple[int | None, int | None, int | None]
    maximum: tuple[int | None, int | None, int | None]
    explicit: bool


NO_COVERAGE = CoverageSpec((None,) * 3, (None,) * 3, (None,) * 3, False)


@dataclass(frozen=True)
class CoverageTable:
    rules: tuple[CoverageRule, ...] = ()

    def spec_for(self, team_key: str, loc_key: str | None, d: date, monday: date, norm) -> CoverageSpec:
        """Most specific matching rule wins: date > week > default; location-specific > team-wide."""
        best: tuple[int, CoverageRule] | None = None
        for r in self.rules:
            if norm(r.team) != team_key:
                continue
            if r.location is not None and loc_key is not None and norm(r.location) != loc_key:
                continue
            if r.location is not None and loc_key is None:
                continue
            if r.on_date is not None and r.on_date != d:
                continue
            if r.week_start is not None and r.week_start != monday:
                continue
            score = (4 if r.on_date else 2 if r.week_start else 0) + (1 if r.location is not None else 0)
            if best is None or score > best[0]:
                best = (score, r)
        if best is None:
            return NO_COVERAGE
        r = best[1]
        return CoverageSpec(r.target, r.minimum, r.maximum, True)

    @property
    def is_empty(self) -> bool:
        return not self.rules

    def to_rows(self) -> list[list]:
        rows = []
        for r in self.rules:
            rows.append(
                [r.team, r.location or "", r.week_start, r.on_date]
                + list(r.target) + list(r.minimum) + list(r.maximum)
            )
        return rows


# ----------------------------------------------------------------- history
@dataclass(frozen=True)
class HistoryRecord:
    employee_id: str
    week_start: date  # Monday of the most recent counted week
    shift: Shift
    phase: int | None = None
    counts: tuple[int, int, int] = (0, 0, 0)  # cumulative weeks worked on S1/S2/S3 (through week_start)
    last_end: datetime | None = None  # last actual shift end (tz-aware)
    anchor: date | None = None
    source: str = ""


@dataclass(frozen=True)
class RotationHistory:
    records: dict[str, HistoryRecord] = field(default_factory=dict)

    def get(self, employee_id: str) -> HistoryRecord | None:
        return self.records.get(employee_id)

    def __len__(self) -> int:
        return len(self.records)


def balanced_priority_order() -> tuple[Shift, ...]:
    return SHIFT_ORDER
