"""Algorithm A - deterministic grouped round-robin (simple balanced case only) and history reconciliation."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from ..domain.policies import (
    AnchorStrategy,
    CoverageTable,
    FridayMode,
    RotationHistory,
    SchedulingPolicy,
    WeekendPolicy,
)
from ..domain.roster import Group
from ..domain.shift import SHIFT_ORDER, Shift
from .calendar_utils import MonthInfo, week_index
from .diagnostics import Diagnostic, Severity


def anchor_for(policy: SchedulingPolicy, info: MonthInfo) -> date:
    if policy.anchor_strategy == AnchorStrategy.BASE_MONDAY:
        return info.first_monday
    return policy.anchor_date


def is_simple_case(
    groups: tuple[Group, ...], policy: SchedulingPolicy, coverage: CoverageTable
) -> tuple[bool, list[str]]:
    """Round robin never silently passes unsupported conditions; returns the reasons it cannot be used."""
    reasons: list[str] = []
    if not coverage.is_empty:
        reasons.append("explicit coverage targets/limits are defined")
    if policy.weekend_policy == WeekendPolicy.STRICT_CALENDAR and policy.friday_mode == FridayMode.NONE:
        reasons.append("strict calendar weekend without a Friday S2 rule makes S2 weeks infeasible")
    n_restricted = sum(1 for g in groups for e in g.employees if e.has_restrictions)
    if n_restricted:
        reasons.append(f"{n_restricted} employee(s) have restrictions, fixed shifts, leave or employment dates")
    return (not reasons), reasons


@dataclass
class RoundRobinResult:
    week_shifts: dict[str, dict[date, Shift]]
    phases: dict[str, int]
    anchor: date
    warnings: list[str] = field(default_factory=list)


def round_robin(
    groups: tuple[Group, ...], info: MonthInfo, policy: SchedulingPolicy, history: RotationHistory
) -> RoundRobinResult:
    """phase = index % 3 inside each (stably sorted) group; shift(week) = (phase + week_index) % 3.

    Employees with usable history continue from their recorded shift instead, so months chain exactly.
    """
    anchor = anchor_for(policy, info)
    mondays = [w.monday for w in info.weeks]
    week_shifts: dict[str, dict[date, Shift]] = {}
    phases: dict[str, int] = {}
    warnings: list[str] = []
    missing = 0
    for g in groups:
        for idx, e in enumerate(g.employees):  # employees are pre-sorted by team, location, id
            rec = history.get(e.employee_id)
            ws: dict[date, Shift] = {}
            if rec is not None:
                base = rec.shift.idx
                for m in mondays:
                    ws[m] = SHIFT_ORDER[(base + (m - rec.week_start).days // 7) % 3]
                phases[e.employee_id] = (ws[mondays[0]].idx - week_index(mondays[0], anchor)) % 3
            else:
                if len(history):
                    missing += 1
                phase = idx % 3
                phases[e.employee_id] = phase
                for m in mondays:
                    ws[m] = SHIFT_ORDER[(phase + week_index(m, anchor)) % 3]
            week_shifts[e.employee_id] = ws
    if missing:
        warnings.append(
            f"{missing} employee(s) have no rotation history; their phase was computed from the anchor "
            f"({anchor.isoformat()}) and their position in the sorted group, so continuity is not guaranteed for them."
        )
    return RoundRobinResult(week_shifts, phases, anchor, warnings)


def reconcile_history(
    employee_ids: set[str], history: RotationHistory, info: MonthInfo
) -> tuple[RotationHistory, list[Diagnostic]]:
    """Verify imported history against the selected month; conflicts are reported, never silently inferred."""
    usable: dict[str, object] = {}
    diags: list[Diagnostic] = []
    unknown = sorted(set(history.records) - employee_ids)
    if unknown:
        shown = ", ".join(unknown[:8]) + (" ..." if len(unknown) > 8 else "")
        diags.append(Diagnostic(Severity.WARNING, "HISTORY_UNKNOWN_ID",
                                f"{len(unknown)} rotation-history ID(s) match no employee and were ignored: {shown}"))
    future: list[str] = []
    stale: list[str] = []
    for eid, rec in history.records.items():
        if eid not in employee_ids:
            continue
        if rec.week_start > info.first_monday:
            future.append(eid)
            continue
        if (info.first_monday - rec.week_start).days > 7:
            stale.append(eid)
        usable[eid] = rec
    if future:
        diags.append(Diagnostic(
            Severity.ERROR, "HISTORY_AFTER_MONTH_START",
            f"{len(future)} history row(s) are dated after the first week of the selected month "
            f"(e.g. {future[0]}). The history seems to belong to a later period than the roster being generated.",
            "Select the month that follows the history, or remove the Rotation History sheet.",
        ))
    if stale:
        diags.append(Diagnostic(
            Severity.WARNING, "HISTORY_STALE",
            f"{len(stale)} employee(s) have history older than the week before this month; rotation is projected "
            "forward but not enforced across the gap.",
        ))
    if usable and len(usable) < len(employee_ids):
        diags.append(Diagnostic(
            Severity.WARNING, "HISTORY_PARTIAL",
            f"History exists for {len(usable)} of {len(employee_ids)} employees; the rest start from the anchor phase.",
        ))
    if not usable and len(employee_ids):
        diags.append(Diagnostic(Severity.INFO, "HISTORY_MISSING",
                                "No rotation history supplied: rotation starts from the anchor strategy."))
    return RotationHistory(usable), diags  # type: ignore[arg-type]
