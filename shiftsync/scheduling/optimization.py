"""Algorithm B - local OR-Tools CP-SAT model (no network, no AI). One independent model per scheduling pool.

Binary x[e, w, s] = employee e works shift s in Monday-week w. Day cells are derived from x; no per-day variables.
Objective stages are solved sequentially (lexicographic); each proven optimum is fixed before the next stage.
"""

from __future__ import annotations

import threading
import time as _time
from dataclasses import dataclass, field
from datetime import date, timedelta

from ortools.sat.python import cp_model

from ..domain.employee import Employee, norm_key
from ..domain.policies import (
    CoverageTable,
    FridayMode,
    PoolBy,
    RotationHistory,
    RotationMode,
    SchedulingPolicy,
    WeekendPolicy,
)
from ..domain.roster import Group
from ..domain.shift import SHIFT_ORDER, Shift, elapsed_hours, get_tz, interval_for
from .allocation import balanced_counts, rotation_count_preview
from .builder import friday_code
from .calendar_utils import MonthInfo, week_index
from .diagnostics import Diagnostic, Severity
from .rotation import anchor_for

RELAXABLE = ("rotation", "coverage", "rest", "history", "weekend")
RELAX_TEXT = {
    "rotation": "weekly rotation rule",
    "coverage": "hard minimum/maximum staffing limits",
    "rest": "minimum rest between shifts",
    "history": "continuity with the previous roster (rotation history)",
    "weekend": "strict-weekend Friday S2 prohibition",
}


@dataclass
class GroupResult:
    group: Group
    status: str  # OPTIMAL | FEASIBLE | UNKNOWN | INFEASIBLE | CANCELLED
    week_shifts: dict[str, dict[date, Shift]] = field(default_factory=dict)
    seconds: float = 0.0
    stage_values: dict[str, int] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)


class _Cancel(cp_model.CpSolverSolutionCallback):
    def __init__(self, event: threading.Event | None):
        super().__init__()
        self._event = event

    def on_solution_callback(self) -> None:
        if self._event is not None and self._event.is_set():
            stop = getattr(self, "stop_search", None) or self.StopSearch
            stop()


class _Model:
    def __init__(self, group: Group, info: MonthInfo, policy: SchedulingPolicy, coverage: CoverageTable,
                 history: RotationHistory, relax: frozenset[str]):
        self.g, self.info, self.pol, self.cov, self.hist, self.relax = group, info, policy, coverage, history, relax
        self.m = cp_model.CpModel()
        self.tz = get_tz(policy.timezone)
        self.strict_weekend = policy.weekend_policy == WeekendPolicy.STRICT_CALENDAR
        self.x: dict[tuple[int, date, Shift], cp_model.IntVar] = {}
        self.work: dict[tuple[int, date], list[date]] = {}
        self.allowed: dict[tuple[int, date], list[Shift]] = {}
        self.weeks_of: dict[int, list[date]] = {}
        self.stages: list[tuple[str, cp_model.LinearExprT]] = []
        self.build()

    # -------------------------------------------------------------- helpers
    def code_for(self, d: date, s: Shift) -> str:
        return friday_code(s, self.pol) if d.weekday() == 4 else s.value

    def interval(self, d: date, s: Shift):
        return interval_for(d, self.code_for(d, s), self.tz, self.pol.friday_alt_end)

    def gap(self, d1: date, s1: Shift, d2: date, s2: Shift) -> float | None:
        i1, i2 = self.interval(d1, s1), self.interval(d2, s2)
        if i1 is None or i2 is None:
            return None
        return elapsed_hours(i1[1], i2[0])

    def exempt_rotation(self, e: Employee) -> bool:
        return len(e.eligible_shifts) <= 1

    # ---------------------------------------------------------------- build
    def build(self) -> None:
        m, pol, info = self.m, self.pol, self.info
        emps = self.g.employees
        monday_dates = {w.monday: w.dates for w in info.weeks}
        for ei, e in enumerate(emps):
            ws: list[date] = []
            for monday, ds in monday_dates.items():
                wd = [d for d in ds if d.weekday() < 5 and e.available_on(d)]
                if not wd:
                    continue
                self.work[(ei, monday)] = wd
                ws.append(monday)
                allowed = sorted(e.eligible_shifts, key=lambda s: s.idx)
                if (self.strict_weekend and pol.friday_mode == FridayMode.NONE and "weekend" not in self.relax
                        and any(d.weekday() == 4 for d in wd)):
                    allowed = [s for s in allowed if s != Shift.S2]
                if pol.min_rest_hours is not None and "rest" not in self.relax:
                    allowed = [s for s in allowed if self._same_week_rest_ok(wd, s)]
                self.allowed[(ei, monday)] = allowed
                for s in allowed:
                    self.x[(ei, monday, s)] = m.new_bool_var(f"x_{ei}_{monday:%m%d}_{s.value}")
                if allowed:
                    m.add_exactly_one([self.x[(ei, monday, s)] for s in allowed])
                else:
                    m.add_bool_or([])  # no admissible shift: infeasible by construction
            self.weeks_of[ei] = ws
        self._history_and_rotation()
        self._rest()
        self._coverage()
        self._fairness_and_tiebreak()

    def _same_week_rest_ok(self, wd: list[date], s: Shift) -> bool:
        for a, b in zip(wd, wd[1:], strict=False):
            if (b - a).days != 1:
                continue
            g = self.gap(a, s, b, s)
            if g is not None and g + 1e-9 < (self.pol.min_rest_hours or 0):
                return False
        return True

    def xv(self, ei: int, monday: date, s: Shift):
        return self.x.get((ei, monday, s))

    def _history_and_rotation(self) -> None:
        m, pol = self.m, self.pol
        dev_terms = []
        for ei, e in enumerate(self.g.employees):
            weeks = self.weeks_of[ei]
            if not weeks:
                continue
            rec = self.hist.get(e.employee_id)
            exempt = self.exempt_rotation(e)
            repeat_ok = e.employee_id in pol.repeat_exceptions
            # --- history
            if rec is not None and "history" not in self.relax:
                first = weeks[0]
                if rec.week_start == first:
                    v = self.xv(ei, first, rec.shift)
                    if v is None:
                        m.add_bool_or([])
                    else:
                        m.add(v == 1)
                elif rec.week_start + timedelta(days=7) == first and not exempt and "rotation" not in self.relax:
                    nxt = self.xv(ei, first, rec.shift.next())
                    if pol.rotation_mode == RotationMode.STRICT_CYCLE:
                        if nxt is None:
                            m.add_bool_or([])
                        else:
                            m.add(nxt == 1)
                    else:
                        if not repeat_ok:
                            same = self.xv(ei, first, rec.shift)
                            if same is not None:
                                m.add(same == 0)
                        dev_terms.append(1 - nxt if nxt is not None else 1)
            # --- consecutive working weeks
            if exempt or "rotation" in self.relax:
                continue
            for w1, w2 in zip(weeks, weeks[1:], strict=False):
                if pol.rotation_mode == RotationMode.STRICT_CYCLE:
                    for s in SHIFT_ORDER:
                        a, b = self.xv(ei, w1, s), self.xv(ei, w2, s.next())
                        if a is None:
                            continue
                        if b is None:
                            m.add(a == 0)
                        else:
                            m.add(a == b)
                else:
                    if not repeat_ok:
                        for s in SHIFT_ORDER:
                            a, b = self.xv(ei, w1, s), self.xv(ei, w2, s)
                            if a is not None and b is not None:
                                m.add(a + b <= 1)
                    nv = m.new_bool_var(f"nxt_{ei}_{w2:%m%d}")
                    for s in SHIFT_ORDER:
                        a, b = self.xv(ei, w1, s), self.xv(ei, w2, s.next())
                        if a is None:
                            continue
                        if b is None:
                            m.add(nv == 0).only_enforce_if(a)
                        else:
                            m.add_implication(a, b).only_enforce_if(nv)  # nv & a -> b
                    # nv implies the transition is cyclic; maximise nv via the deviation objective
                    dev_terms.append(1 - nv)
        if dev_terms:
            self.stages.append(("rotation_deviations", sum(dev_terms)))

    def _rest(self) -> None:
        pol = self.pol
        if pol.min_rest_hours is None or "rest" in self.relax:
            return
        m = self.m
        for ei, e in enumerate(self.g.employees):
            weeks = self.weeks_of[ei]
            rec = self.hist.get(e.employee_id)
            if rec is not None and rec.last_end is not None and weeks:
                first = weeks[0]
                for t in self.allowed[(ei, first)]:
                    st = self.interval(self.work[(ei, first)][0], t)
                    if st and (st[0] < rec.last_end or elapsed_hours(rec.last_end, st[0]) + 1e-9 < pol.min_rest_hours):
                        m.add(self.x[(ei, first, t)] == 0)
            for w1, w2 in zip(weeks, weeks[1:], strict=False):
                last, firstd = self.work[(ei, w1)][-1], self.work[(ei, w2)][0]
                for s in self.allowed[(ei, w1)]:
                    for t in self.allowed[(ei, w2)]:
                        g = self.gap(last, s, firstd, t)
                        if g is not None and g + 1e-9 < pol.min_rest_hours:
                            m.add(self.x[(ei, w1, s)] + self.x[(ei, w2, t)] <= 1)

    def _coverage(self) -> None:
        m, pol, info = self.m, self.pol, self.info
        pooled = pol.pool_by == PoolBy.TEAM
        team_key = self.g.key[0]
        loc_key = None if pooled else self.g.key[1]
        deficits: dict[Shift, list] = {s: [] for s in SHIFT_ORDER}
        excess: list = []
        for d in info.dates:
            if d.weekday() >= 5:
                continue
            monday = d - timedelta(days=d.weekday())
            avail = sum(1 for e in self.g.employees if e.available_on(d))
            if avail == 0:
                continue
            spec = self.cov.spec_for(team_key, loc_key, d, monday, norm_key)
            targets = spec.target if spec.explicit else balanced_counts(avail)
            for s in SHIFT_ORDER:
                terms = []
                for ei, _e in enumerate(self.g.employees):
                    if (ei, monday) not in self.work or d not in self.work[(ei, monday)]:
                        continue
                    if s == Shift.S2 and d.weekday() == 4 and self.strict_weekend and pol.friday_mode == FridayMode.EXEMPT:
                        continue
                    v = self.xv(ei, monday, s)
                    if v is not None:
                        terms.append(v)
                cnt = sum(terms) if terms else 0
                i = s.idx
                if "coverage" not in self.relax:
                    lo, hi = spec.minimum[i], spec.maximum[i]
                    if lo is not None:
                        m.add(cnt >= lo)
                    if hi is not None:
                        m.add(cnt <= hi)
                t = targets[i]
                if t is not None and t > 0:
                    dv = m.new_int_var(0, t, f"def_{d:%m%d}_{s.value}")
                    m.add(dv >= t - cnt)
                    deficits[s].append(dv)
                if s != pol.overflow_shift and terms:
                    ev = m.new_int_var(0, len(terms), f"ex_{d:%m%d}_{s.value}")
                    m.add(ev >= cnt - (t or 0))
                    excess.append(ev)
        for s in SHIFT_ORDER:
            if deficits[s]:
                self.stages.append((f"deficit_{s.value}", sum(deficits[s])))
        if excess:
            self.stages.append(("excess_non_overflow", sum(excess)))
        # keep the coverage stages before rotation deviations: S1, S2, S3 deficits, excess, then rotation
        order = {"deficit_S1": 0, "deficit_S2": 1, "deficit_S3": 2, "excess_non_overflow": 3}
        self.stages.sort(key=lambda t: order.get(t[0], 4))

    def _fairness_and_tiebreak(self) -> None:
        m = self.m
        emps = self.g.employees
        for s in (Shift.S3, Shift.S2):
            loads = []
            for ei, e in enumerate(emps):
                if s not in e.eligible_shifts or not self.weeks_of[ei]:
                    continue
                rec = self.hist.get(e.employee_id)
                base = rec.counts[s.idx] if rec else 0
                vs = [self.xv(ei, w, s) for w in self.weeks_of[ei]]
                loads.append(base + sum(v for v in vs if v is not None))
            if len(loads) >= 2:
                hi = m.new_int_var(0, 10_000, f"hi_{s.value}")
                lo = m.new_int_var(0, 10_000, f"lo_{s.value}")
                for ld in loads:
                    m.add(hi >= ld)
                    m.add(lo <= ld)
                self.stages.append((f"fairness_{s.value}", hi - lo))
        anchor = anchor_for(self.pol, self.info)
        tb = []
        for ei in range(len(emps)):
            for w in self.weeks_of[ei]:
                pattern = SHIFT_ORDER[(ei % 3 + week_index(w, anchor)) % 3]
                for s in self.allowed[(ei, w)]:
                    if s != pattern:
                        tb.append(self.x[(ei, w, s)])
        if tb:
            self.stages.append(("tie_break_round_robin_pattern", sum(tb)))


def _solve_model(mdl: _Model, time_limit: float, cancel: threading.Event | None, stage_names: bool = True):
    pol = mdl.pol
    status_rank = {cp_model.OPTIMAL: "OPTIMAL", cp_model.FEASIBLE: "FEASIBLE",
                   cp_model.INFEASIBLE: "INFEASIBLE", cp_model.UNKNOWN: "UNKNOWN",
                   cp_model.MODEL_INVALID: "INFEASIBLE"}
    stages = mdl.stages
    values: dict[str, int] = {}
    overall = "OPTIMAL"
    deadline = _time.monotonic() + time_limit
    last_solver = None
    n = max(1, len(stages))
    stage_list = stages if stages else [("feasibility", 0)]
    for k, (name, expr) in enumerate(stage_list):
        left = deadline - _time.monotonic()
        if left <= 0.05 and last_solver is not None:
            overall = "FEASIBLE"
            break
        mdl.m.clear_objective()
        mdl.m.minimize(expr)
        solver = cp_model.CpSolver()
        p = solver.parameters
        share = max(0.2, left / max(1, n - k))
        primary = name.startswith(("deficit_", "excess_"))
        p.max_time_in_seconds = share if primary else min(share, max(1.0, 0.25 * time_limit))
        p.linearization_level = 2  # stronger LP bound: proves the rotation stage optimal ~3x faster
        p.random_seed = pol.seed
        p.num_workers = 1 if pol.deterministic else 4
        p.log_search_progress = False
        cb = _Cancel(cancel)
        st = solver.solve(mdl.m, cb) if cancel is not None else solver.solve(mdl.m)
        label = status_rank.get(st, "UNKNOWN")
        if cancel is not None and cancel.is_set():
            return "CANCELLED", None, values
        if label == "INFEASIBLE":
            return ("INFEASIBLE" if last_solver is None else overall), last_solver, values
        if label == "UNKNOWN":
            return ("UNKNOWN" if last_solver is None else "FEASIBLE"), last_solver, values
        if label == "FEASIBLE":
            overall = "FEASIBLE"
        best = int(round(solver.objective_value))
        values[name] = best
        last_solver = solver
        mdl.m.add(expr <= best)  # fix the (proven, or best-known) optimum
        mdl.m.clear_hints()
        for var in mdl.x.values():
            mdl.m.add_hint(var, solver.value(var))
    _ = stage_names
    return overall, last_solver, values


def _extract(mdl: _Model, solver) -> dict[str, dict[date, Shift]]:
    out: dict[str, dict[date, Shift]] = {e.employee_id: {} for e in mdl.g.employees}
    for (ei, monday, s), var in mdl.x.items():
        if solver.value(var):
            out[mdl.g.employees[ei].employee_id][monday] = s
    return out


def solve_group(group: Group, info: MonthInfo, policy: SchedulingPolicy, coverage: CoverageTable,
                history: RotationHistory, cancel: threading.Event | None = None,
                time_limit: float | None = None) -> GroupResult:
    t0 = _time.monotonic()
    limit = time_limit or policy.solver_time_limit_s
    mdl = _Model(group, info, policy, coverage, history, frozenset())
    status, solver, values = _solve_model(mdl, limit, cancel)
    res = GroupResult(group, status, seconds=_time.monotonic() - t0, stage_values=values)
    if status in ("OPTIMAL", "FEASIBLE") and solver is not None:
        res.week_shifts = _extract(mdl, solver)
    elif status == "INFEASIBLE":
        res.diagnostics = diagnose_infeasible(group, info, policy, coverage, history)
    elif status == "UNKNOWN":
        res.diagnostics = [Diagnostic(
            Severity.ERROR, "SOLVER_UNKNOWN",
            f"No roster found for {group.label} within {limit:g}s (status UNKNOWN - not proven infeasible).",
            "Increase the solver time limit or simplify restrictions.")]
    res.seconds = _time.monotonic() - t0
    return res


def diagnose_infeasible(group: Group, info: MonthInfo, policy: SchedulingPolicy, coverage: CoverageTable,
                        history: RotationHistory) -> list[Diagnostic]:
    """Re-solve with one rule family relaxed at a time to name the rules that make the pool infeasible."""
    blockers: list[str] = []
    for fam in RELAXABLE:
        mdl = _Model(group, info, policy, coverage, history, frozenset({fam}))
        st, _s, _v = _solve_model(mdl, 3.0, None)
        if st in ("OPTIMAL", "FEASIBLE"):
            blockers.append(fam)
    out: list[Diagnostic] = []
    n = len(group.employees)
    if not blockers:
        # try dropping everything but hard employee eligibility
        mdl = _Model(group, info, policy, coverage, history, frozenset(RELAXABLE))
        st, _s, _v = _solve_model(mdl, 3.0, None)
        if st in ("OPTIMAL", "FEASIBLE"):
            out.append(Diagnostic(
                Severity.ERROR, "INFEASIBLE_COMBINATION",
                f"{group.label} ({n} employees): the rules are only infeasible in combination "
                "(rotation, staffing limits, rest, history and weekend rules together).",
                "Relax at least two of: rotation mode, hard staffing limits, minimum rest, Friday S2 rule."))
        else:
            out.append(Diagnostic(
                Severity.ERROR, "INFEASIBLE_ELIGIBILITY",
                f"{group.label}: employee eligibility itself is contradictory (fixed/allowed shifts, leave, "
                "dates or same-week rest cannot be satisfied).",
                "Check fixed shifts, allowed shifts and the minimum-rest hours."))
        return out
    for fam in blockers:
        msg = f"{group.label} ({n} employees): infeasible because of the {RELAX_TEXT[fam]}."
        hint = ""
        if fam == "rotation" and policy.rotation_mode == RotationMode.STRICT_CYCLE:
            q = _first_quota(group, info, coverage)
            ex = ""
            if q:
                prev = rotation_count_preview(q, 3)
                ex = " For example fixed quota " + " -> ".join("/".join(map(str, c)) for c in prev) + " when rotated."
            msg += (" STRICT_CYCLE moves every employee to the next shift each week, so weekly head-counts rotate "
                    "cyclically and cannot stay at fixed hard quotas." + ex)
            hint = "Use FLEXIBLE_FAIR rotation, make the quotas soft targets, or change the staffing."
        elif fam == "weekend":
            msg += (" Under strict calendar weekend a Friday S2 shift ends Saturday 00:30, so no S2 week is possible "
                    "and the required coverage/rotation needs S2.")
            hint = "Select a Friday alternate-timing or exemption rule, or switch to roster-date weekend with acknowledgement."
        elif fam == "coverage":
            msg += " The hard minimum/maximum counts cannot be met with the available employees on each date."
            hint = "Lower the hard minimum, raise the maximum, or add employees / remove leave."
        elif fam == "rest":
            msg += f" Minimum rest of {policy.min_rest_hours:g}h cannot be honoured between the required shifts."
            hint = "Reduce the minimum rest hours or allow other shifts."
        elif fam == "history":
            msg += " The shifts already rostered in the previous period conflict with the new month's rules."
            hint = "Review the Rotation History sheet or change the weekend/rotation policy."
        out.append(Diagnostic(Severity.ERROR, f"INFEASIBLE_{fam.upper()}", msg, hint))
    return out


def _first_quota(group: Group, info: MonthInfo, coverage: CoverageTable):
    pooled_key = group.key
    d = next((d for d in info.dates if d.weekday() < 5), None)
    if d is None:
        return None
    monday = d - timedelta(days=d.weekday())
    spec = coverage.spec_for(pooled_key[0], pooled_key[1] if len(pooled_key) > 1 else None, d, monday, norm_key)
    if not spec.explicit:
        return None
    vals = [(spec.minimum[i] if spec.minimum[i] is not None else (spec.target[i] or 0)) or 0 for i in range(3)]
    return (vals[0], vals[1], vals[2])
