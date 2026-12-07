"""Generation service: policy checks -> strategy -> canonical roster -> independent validation."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime

from .. import RULES_VERSION
from ..domain.employee import Employee
from ..domain.policies import (
    CoverageTable,
    RotationHistory,
    SchedulingPolicy,
    Strategy,
)
from ..domain.roster import Override, Roster, SolverInfo, build_groups, freeze_mapping
from ..domain.shift import SHIFT_ORDER, Shift
from ..scheduling.builder import build_codes
from ..scheduling.calendar_utils import MonthInfo, month_info, week_index
from ..scheduling.diagnostics import Diagnostic, Severity, policy_conflict_diagnostics
from ..scheduling.optimization import solve_group
from ..scheduling.rotation import anchor_for, is_simple_case, reconcile_history, round_robin
from ..scheduling.validator import ValidationReport, validate_roster

Progress = Callable[[str, float | None], None]


@dataclass
class GenerateRequest:
    employees: list[Employee]
    year: int
    month: int
    policy: SchedulingPolicy
    coverage: CoverageTable = field(default_factory=CoverageTable)
    history: RotationHistory = field(default_factory=RotationHistory)
    source_name: str = ""


@dataclass
class GenerationResult:
    status: str  # OK | INVALID | INFEASIBLE | POLICY_ERROR | CANCELLED | UNKNOWN
    roster: Roster | None = None
    report: ValidationReport | None = None
    diagnostics: list[Diagnostic] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "OK" and self.roster is not None and self.report is not None and self.report.ok


def fingerprint(req: GenerateRequest) -> str:
    h = hashlib.sha256()
    for e in sorted(req.employees, key=Employee.sort_key):
        h.update(repr((e.employee_id, e.name, e.team, e.location, sorted(s.value for s in e.allowed_shifts),
                       e.fixed_shift, e.start_date, e.end_date, e.active, sorted(e.leave_dates))).encode())
    h.update(f"{req.year}-{req.month}".encode())
    h.update(repr(req.policy.to_rows()).encode())
    h.update(repr(req.coverage.to_rows()).encode())
    h.update(repr(sorted((k, v.week_start, v.shift) for k, v in req.history.records.items())).encode())
    return h.hexdigest()


def generate_roster(req: GenerateRequest, progress: Progress | None = None,
                    cancel: threading.Event | None = None) -> GenerationResult:
    def tick(stage: str, frac: float | None = None) -> None:
        if progress:
            progress(stage, frac)

    t_start = time.perf_counter()
    res = GenerationResult("POLICY_ERROR")
    try:
        info = month_info(req.year, req.month)
    except ValueError as exc:
        res.diagnostics.append(Diagnostic(Severity.ERROR, "BAD_MONTH", str(exc)))
        return res
    for msg in req.policy.problems():
        res.diagnostics.append(Diagnostic(Severity.ERROR, "POLICY", msg))
    if not req.employees:
        res.diagnostics.append(Diagnostic(Severity.ERROR, "NO_EMPLOYEES", "No employees to schedule."))
    ids = [e.employee_id for e in req.employees]
    if len(ids) != len(set(ids)):
        res.diagnostics.append(Diagnostic(Severity.ERROR, "DUP_ID", "Duplicate employee IDs; fix the input first."))
    if any(d.severity == Severity.ERROR for d in res.diagnostics):
        return res
    res.diagnostics.extend(policy_conflict_diagnostics(req.policy))

    tick("Reconciling rotation history", 0.05)
    history, hdiags = reconcile_history(set(ids), req.history, info)
    res.diagnostics.extend(hdiags)
    if any(d.severity == Severity.ERROR for d in hdiags):
        return res

    groups = build_groups(req.employees, req.policy.pool_by)
    ordered = tuple(e for g in groups for e in g.employees)
    simple, reasons = is_simple_case(groups, req.policy, req.coverage)
    strategy = req.policy.strategy
    use_rr = (strategy == Strategy.ROUND_ROBIN) or (strategy == Strategy.AUTO and simple)
    if strategy == Strategy.ROUND_ROBIN and not simple:
        res.diagnostics.append(Diagnostic(
            Severity.ERROR, "ROUND_ROBIN_UNSUPPORTED",
            "The deterministic round-robin strategy cannot be used: " + "; ".join(reasons) + ".",
            "Choose Automatic or the constraint solver."))
        return res

    fallback = ""
    attempts = ["RR", "CP"] if use_rr and strategy == Strategy.AUTO else (["RR"] if use_rr else ["CP"])
    for attempt in attempts:
        if cancel is not None and cancel.is_set():
            res.status = "CANCELLED"
            return res
        t0 = time.perf_counter()
        if attempt == "RR":
            tick("Allocating shifts (deterministic round robin)", 0.2)
            rr = round_robin(groups, info, req.policy, history)
            week_shifts, phases, anchor, extra_notes = rr.week_shifts, rr.phases, rr.anchor, rr.warnings
            solver_info = SolverInfo("ROUND_ROBIN", "DETERMINISTIC", 0.0, tuple(extra_notes), anchor,
                                     req.policy.anchor_strategy.value,
                                     {"phase": "index % 3", "week_index": "weeks since anchor Monday"})
        else:
            solved = _run_cp_sat(groups, info, req, history, cancel, tick)
            if isinstance(solved, GenerationResult):
                res.diagnostics.extend(solved.diagnostics)
                res.status = solved.status
                return res
            week_shifts, status, notes, secs = solved
            anchor = anchor_for(req.policy, info)
            phases = _phases(week_shifts, anchor)
            solver_info = SolverInfo(
                "CP_SAT", status, secs, tuple(notes), anchor, req.policy.anchor_strategy.value,
                {"workers": "1" if req.policy.deterministic else "4", "seed": str(req.policy.seed),
                 "time_limit_per_pool_s": f"{req.policy.solver_time_limit_s:g}", "objective": "lexicographic stages"},
                fallback)
        res.timings["allocate_s"] = time.perf_counter() - t0
        tick("Building roster", 0.8)
        roster = _make_roster(req, info, groups, ordered, week_shifts, phases, history, solver_info)
        tick("Independent validation", 0.9)
        t1 = time.perf_counter()
        report = validate_roster(roster)
        res.timings["validate_s"] = time.perf_counter() - t1
        if report.ok:
            res.roster, res.report, res.status = roster, report, "OK"
            res.timings["total_s"] = time.perf_counter() - t_start
            tick("Done", 1.0)
            return res
        if attempt == "RR" and strategy == Strategy.AUTO:
            fallback = f"Round robin result failed validation ({len(report.errors)} hard errors); constraint solver used."
            res.diagnostics.append(Diagnostic(Severity.WARNING, "RR_FALLBACK", fallback))
            continue
        res.status = "INVALID"
        res.report = report  # kept ONLY for the diagnostic report; no roster is published
        res.diagnostics.append(Diagnostic(
            Severity.ERROR, "VALIDATION_FAILED",
            f"The generated roster failed independent validation ({len(report.errors)} hard errors) and was withheld."))
        return res
    return res


def _phases(week_shifts: dict[str, dict[date, Shift]], anchor: date) -> dict[str, int]:
    out = {}
    for eid, ws in week_shifts.items():
        if ws:
            m = min(ws)
            out[eid] = (ws[m].idx - week_index(m, anchor)) % 3
    return out


def _run_cp_sat(groups, info: MonthInfo, req: GenerateRequest, history, cancel, tick):
    week_shifts: dict[str, dict[date, Shift]] = {}
    notes: list[str] = []
    statuses: list[str] = []
    total = len(groups)
    t0 = time.perf_counter()
    for i, g in enumerate(groups):
        tick(f"Solving {g.label} ({i + 1}/{total})", 0.1 + 0.7 * i / max(1, total))
        if cancel is not None and cancel.is_set():
            return GenerationResult("CANCELLED")
        gr = solve_group(g, info, req.policy, req.coverage, history, cancel)
        if gr.status == "CANCELLED":
            return GenerationResult("CANCELLED")
        if gr.status not in ("OPTIMAL", "FEASIBLE"):
            r = GenerationResult("INFEASIBLE" if gr.status == "INFEASIBLE" else "UNKNOWN")
            r.diagnostics = gr.diagnostics or [Diagnostic(Severity.ERROR, "SOLVER_" + gr.status, f"{g.label}: {gr.status}")]
            return r
        statuses.append(gr.status)
        week_shifts.update(gr.week_shifts)
        if gr.status == "FEASIBLE":
            notes.append(f"{g.label}: time limit reached, best feasible solution (not proven optimal).")
    status = "FEASIBLE" if "FEASIBLE" in statuses else "OPTIMAL"
    return week_shifts, status, notes, time.perf_counter() - t0


def _make_roster(req, info, groups, ordered, week_shifts, phases, history, solver_info) -> Roster:
    codes = {e.employee_id: build_codes(e, info.dates, week_shifts.get(e.employee_id, {}), req.policy)
             for e in ordered}
    return Roster(
        info=info, employees=ordered, codes=freeze_mapping(codes),
        week_shifts=freeze_mapping({k: freeze_mapping(v) for k, v in week_shifts.items()}),
        policy=req.policy, coverage=req.coverage, history=history, groups=groups, solver=solver_info,
        generated_at=datetime.now().astimezone(), fingerprint=fingerprint(req), rules_version=RULES_VERSION,
        phases=freeze_mapping(phases), source_name=req.source_name,
    )


def apply_override(roster: Roster, employee_id: str, monday: date, shift: Shift,
                   reason: str) -> tuple[Roster | None, ValidationReport]:
    """Session-only manual override of one employee's weekly shift. Re-validated immediately; rejected if invalid."""
    if not reason.strip():
        raise ValueError("A reason is required for a manual override.")
    emp = roster.employee(employee_id)
    ws = dict(roster.week_shifts.get(employee_id, {}))
    ws[monday] = shift
    new_codes = dict(roster.codes)
    new_codes[employee_id] = build_codes(emp, roster.dates, ws, roster.policy)
    all_ws = {k: dict(v) for k, v in roster.week_shifts.items()}
    all_ws[employee_id] = ws
    ov = Override(employee_id, monday, shift, reason.strip(), datetime.now().astimezone())
    cand = replace(roster, codes=freeze_mapping(new_codes),
                   week_shifts=freeze_mapping({k: freeze_mapping(v) for k, v in all_ws.items()}),
                   overrides=roster.overrides + (ov,))
    rep = validate_roster(cand)
    return (cand if rep.ok else None), rep


def propose_allocation(employees: list[Employee], policy: SchedulingPolicy):
    from ..scheduling.allocation import proposal_for_group, rotation_count_preview
    groups = build_groups(employees, policy.pool_by)
    rows = []
    for g in groups:
        p = proposal_for_group(g, policy)
        c = (p["S1"], p["S2"], p["S3"])
        p["rotation_preview"] = rotation_count_preview(c, 3)  # type: ignore[arg-type]
        rows.append(p)
    return rows


__all__ = ["GenerateRequest", "GenerationResult", "generate_roster", "apply_override", "propose_allocation",
           "SHIFT_ORDER"]
