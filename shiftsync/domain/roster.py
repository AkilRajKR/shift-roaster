"""The canonical, immutable roster result. Dashboard, charts and Excel export all read from this object."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from types import MappingProxyType

from ..scheduling.calendar_utils import MonthInfo
from .employee import Employee, norm_key
from .policies import CoverageTable, PoolBy, RotationHistory, SchedulingPolicy
from .shift import Shift


@dataclass(frozen=True)
class Group:
    """A scheduling pool: (team, location) by default, or a whole team when pooled explicitly."""

    key: tuple[str, ...]
    team: str
    location: str  # "*" when the pool spans every location of the team
    employees: tuple[Employee, ...]

    @property
    def label(self) -> str:
        return self.team if self.location == "*" else f"{self.team} / {self.location}"


def build_groups(employees: list[Employee] | tuple[Employee, ...], pool_by: PoolBy) -> tuple[Group, ...]:
    buckets: dict[tuple[str, ...], list[Employee]] = {}
    for e in sorted(employees, key=Employee.sort_key):
        key: tuple[str, ...] = (norm_key(e.team),) if pool_by == PoolBy.TEAM else tuple(e.group_key)
        buckets.setdefault(key, []).append(e)
    groups = []
    for key, members in buckets.items():
        loc = "*" if pool_by == PoolBy.TEAM else members[0].location
        groups.append(Group(key, members[0].team, loc, tuple(members)))
    return tuple(groups)


@dataclass(frozen=True)
class SolverInfo:
    strategy: str  # ROUND_ROBIN | CP_SAT
    status: str  # OPTIMAL | FEASIBLE | UNKNOWN | INFEASIBLE | DETERMINISTIC
    seconds: float = 0.0
    notes: tuple[str, ...] = ()
    anchor_date: date | None = None
    anchor_strategy: str = ""
    parameters: Mapping[str, str] = field(default_factory=dict)
    fallback_reason: str = ""


@dataclass(frozen=True)
class Override:
    employee_id: str
    week_start: date
    shift: Shift
    reason: str
    made_at: datetime


@dataclass(frozen=True)
class Roster:
    info: MonthInfo
    employees: tuple[Employee, ...]
    codes: Mapping[str, tuple[str, ...]]  # employee_id -> one status code per month date
    week_shifts: Mapping[str, Mapping[date, Shift]]  # employee_id -> Monday -> weekly shift
    policy: SchedulingPolicy
    coverage: CoverageTable
    history: RotationHistory
    groups: tuple[Group, ...]
    solver: SolverInfo
    generated_at: datetime
    fingerprint: str
    rules_version: str
    phases: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))
    overrides: tuple[Override, ...] = ()
    warnings: tuple[str, ...] = ()
    source_name: str = ""

    @property
    def dates(self) -> tuple[date, ...]:
        return self.info.dates

    @property
    def approved_exceptions(self) -> frozenset[tuple[str, date]]:
        return frozenset((o.employee_id, o.week_start) for o in self.overrides)

    def employee(self, employee_id: str) -> Employee:
        for e in self.employees:
            if e.employee_id == employee_id:
                return e
        raise KeyError(employee_id)

    def code(self, employee_id: str, d: date) -> str:
        return self.codes[employee_id][(d - self.info.first).days]


def freeze_mapping(m: Mapping) -> Mapping:
    return MappingProxyType(dict(m))
