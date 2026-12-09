"""What-if analysis: run a scenario on a COPY of the roster with the real engine and validator, then compare.

Nothing in the approved roster or the session changes until the caller explicitly applies the result."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

from ..domain.employee import Employee, norm_key
from ..domain.policies import CoverageRule, CoverageTable
from ..domain.roster import Roster
from ..domain.shift import Shift
from ..scheduling.validator import ValidationReport
from .generate import GenerateRequest
from .ops import Comparison, apply_changes, compare_rosters, regenerate_affected

KINDS = ("leave", "remove", "add", "move", "coverage", "shift")


@dataclass(frozen=True)
class Scenario:
    kind: str  # leave (also covers "unavailable") | remove | add | move | coverage | shift
    employee_ids: tuple[str, ...] = ()
    dates: tuple[date, ...] = ()
    team: str = ""
    location: str = ""
    targets: tuple[int | None, int | None, int | None] = (None, None, None)
    shift: str = ""
    monday: date | None = None
    new_employees: tuple[Employee, ...] = ()

    def describe(self) -> str:
        n = len(self.employee_ids)
        return {"leave": f"{n} employee(s) unavailable on {len(self.dates)} day(s)", "remove": f"remove {n} employee(s)",
                "add": f"add {len(self.new_employees)} employee(s)",
                "move": f"move {n} employee(s) to {self.team or 'same team'} / {self.location or 'same location'}",
                "coverage": f"targets for {self.team} become {self.targets}",
                "shift": f"temporary shift change to {self.shift} for {n} employee(s)"}[self.kind]


@dataclass
class WhatIfResult:
    ok: bool
    reason: str = ""
    roster: Roster | None = None
    report: ValidationReport | None = None
    comparison: Comparison | None = None
    employees: list[Employee] = field(default_factory=list)  # the employee list after the scenario
    coverage: CoverageTable | None = None
    teams: list[str] = field(default_factory=list)


def run_what_if(roster: Roster, report: ValidationReport, employees: list[Employee], template: GenerateRequest,
                sc: Scenario) -> WhatIfResult:
    if sc.kind not in KINDS:
        raise ValueError(f"Unknown scenario: {sc.kind}")
    ids = set(sc.employee_ids)
    emps, cov, affected = list(employees), template.coverage, set(ids)
    if sc.kind == "shift":
        if not (ids and sc.monday and sc.shift):
            return WhatIfResult(False, "Choose employees, a week and a shift.")
        cand, rep = apply_changes(roster, [(i, sc.monday, Shift(sc.shift)) for i in sorted(ids)], f"What-if: {sc.describe()}")
        if cand is None:
            return WhatIfResult(False, "This would break: " + "; ".join(i.message for i in rep.errors[:3]), employees=emps)
        return WhatIfResult(True, "", cand, rep, compare_rosters(roster, report, cand, rep), emps, cov)
    if sc.kind == "leave":
        if not (ids and sc.dates):
            return WhatIfResult(False, "Choose at least one employee and one date.")
        emps = [replace(e, leave_dates=e.leave_dates | frozenset(sc.dates)) if e.employee_id in ids else e for e in emps]
    elif sc.kind == "remove":
        if not ids:
            return WhatIfResult(False, "Choose at least one employee to remove.")
        emps = [e for e in emps if e.employee_id not in ids]
        if not emps:
            return WhatIfResult(False, "That would remove everyone.")
    elif sc.kind == "add":
        if not sc.new_employees:
            return WhatIfResult(False, "Enter at least one new employee.")
        taken = {e.employee_id for e in emps}
        dup = [e.employee_id for e in sc.new_employees if e.employee_id in taken]
        if dup:
            return WhatIfResult(False, f"Employee ID already in use: {', '.join(dup)}.")
        emps += list(sc.new_employees)
        affected = {e.employee_id for e in sc.new_employees}
    elif sc.kind == "move":
        if not ids or not (sc.team or sc.location):
            return WhatIfResult(False, "Choose employees and a new team or location.")
        emps = [replace(e, team=sc.team or e.team, location=sc.location or e.location) if e.employee_id in ids else e
                for e in emps]
    elif sc.kind == "coverage":
        if not sc.team:
            return WhatIfResult(False, "Choose a team.")
        keep = tuple(r for r in cov.rules if not (norm_key(r.team) == norm_key(sc.team) and r.location is None
                                                  and r.on_date is None and r.week_start is None))
        cov = CoverageTable(keep + (CoverageRule(sc.team, None, target=sc.targets, source="what-if"),))
        affected = {e.employee_id for e in emps if norm_key(e.team) == norm_key(sc.team)}
        if not affected:
            return WhatIfResult(False, f"No employees in team '{sc.team}'.")
    tpl = replace(template, coverage=cov)
    out = regenerate_affected(roster, emps, tpl, affected)
    res = out.result
    if res.roster is None or res.report is None or not res.report.ok:
        why = [d.message for d in res.diagnostics[:2]] + [i.message for i in (res.report.errors[:2] if res.report else [])]
        return WhatIfResult(False, "The engine cannot satisfy the hard rules for this scenario: " + ("; ".join(why) or res.status),
                            employees=emps, coverage=cov, teams=out.affected_teams)
    return WhatIfResult(True, "", res.roster, res.report, compare_rosters(roster, report, res.roster, res.report), emps, cov,
                        out.affected_teams)
