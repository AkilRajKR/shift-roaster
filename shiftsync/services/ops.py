"""Roster operations on top of the existing engine: atomic bulk edits, leave, affected-pool regeneration, comparison.

Every operation returns a *candidate* roster plus an independent ValidationReport; nothing is committed until the
caller accepts it (hard errors always mean "do not commit"). The scheduling rules live in scheduling/*; this module only
orchestrates them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from ..domain.employee import Employee, norm_key
from ..domain.policies import RotationHistory
from ..domain.roster import Override, Roster, build_groups, freeze_mapping
from ..domain.shift import LV, Shift
from ..scheduling.builder import build_codes
from ..scheduling.validator import ValidationReport, validate_roster
from .generate import GenerateRequest, GenerationResult, fingerprint, generate_roster

Change = tuple[str, date, Shift]  # (employee_id, Monday of the week, new weekly shift)


def apply_changes(roster: Roster, changes: Iterable[Change], reason: str) -> tuple[Roster | None, ValidationReport]:
    """Apply several weekly-shift changes atomically and validate once. Rejected (None) if any hard rule breaks."""
    if not reason.strip():
        raise ValueError("A reason is required for a manual change.")
    changes = list(changes)
    all_ws = {k: dict(v) for k, v in roster.week_shifts.items()}
    codes = dict(roster.codes)
    now = datetime.now().astimezone()
    ovs: list[Override] = []
    touched: set[str] = set()
    for eid, monday, shift in changes:
        emp = roster.employee(eid)
        all_ws.setdefault(eid, {})[monday] = shift
        touched.add(eid)
        ovs.append(Override(eid, monday, shift, reason.strip(), now))
        _ = emp
    for eid in touched:
        codes[eid] = build_codes(roster.employee(eid), roster.dates, all_ws[eid], roster.policy)
    cand = replace(roster, codes=freeze_mapping(codes),
                   week_shifts=freeze_mapping({k: freeze_mapping(v) for k, v in all_ws.items()}),
                   overrides=roster.overrides + tuple(ovs))
    rep = validate_roster(cand)
    return (cand if rep.ok else None), rep


def apply_leave(roster: Roster, employee_ids: Iterable[str], dates: Iterable[date], *,
                remove: bool = False) -> tuple[Roster | None, ValidationReport]:
    """Add (or remove) leave days for several employees without regenerating the whole roster."""
    ids, days = set(employee_ids), frozenset(d for d in dates if d in set(roster.dates))
    if not ids or not days:
        raise ValueError("Choose at least one employee and one date inside the roster month.")
    emps, codes = [], dict(roster.codes)
    for e in roster.employees:
        if e.employee_id in ids:
            e = replace(e, leave_dates=(e.leave_dates - days) if remove else (e.leave_dates | days))
            codes[e.employee_id] = build_codes(e, roster.dates, roster.week_shifts.get(e.employee_id, {}), roster.policy)
        emps.append(e)
    cand = replace(roster, employees=tuple(emps), codes=freeze_mapping(codes))
    rep = validate_roster(cand)
    return (cand if rep.ok else None), rep


@dataclass
class Regeneration:
    result: GenerationResult
    affected_teams: list[str]
    dropped_overrides: list[Override] = field(default_factory=list)
    kept_overrides: int = 0


def regenerate_affected(roster: Roster, employees: list[Employee], template: GenerateRequest,
                        affected_ids: Iterable[str], *, keep_overrides: bool = True) -> Regeneration:
    """Re-run the engine only for the teams that contain an affected employee, keep everyone else byte-for-byte.

    A team is the safe unit: pools are independent across teams for both pooling modes (borrowing never crosses a
    team), so the rest of the roster cannot be affected. Manual overrides are re-applied where they remain valid."""
    ids = set(affected_ids)
    by_id = {e.employee_id: e for e in employees}
    teams = {norm_key(by_id[i].team) for i in ids if i in by_id}
    teams |= {norm_key(e.team) for e in roster.employees if e.employee_id in ids}
    subset = [e for e in employees if norm_key(e.team) in teams]
    hist = RotationHistory({k: v for k, v in roster.history.records.items() if k in {e.employee_id for e in subset}})
    req = GenerateRequest(subset, template.year, template.month, template.policy, template.coverage, hist,
                          template.source_name)
    res = generate_roster(req)
    names = sorted({e.team for e in subset}, key=str.casefold)
    if res.roster is None:
        return Regeneration(res, names)
    new = res.roster
    keep = [e for e in roster.employees if norm_key(e.team) not in teams and e.employee_id in by_id]
    ordered = tuple(sorted([*keep, *new.employees], key=Employee.sort_key))
    codes = {e.employee_id: (roster.codes[e.employee_id] if e in keep else new.codes[e.employee_id]) for e in ordered}
    ws = {e.employee_id: (roster.week_shifts.get(e.employee_id, {}) if e in keep else new.week_shifts.get(e.employee_id, {}))
          for e in ordered}
    phases = {k: v for k, v in roster.phases.items() if k in {e.employee_id for e in keep}} | dict(new.phases)
    kept_ov = tuple(o for o in roster.overrides if o.employee_id in {e.employee_id for e in keep})
    merged = replace(
        roster, employees=ordered, codes=freeze_mapping(codes),
        week_shifts=freeze_mapping({k: freeze_mapping(v) for k, v in ws.items()}),
        groups=build_groups(list(ordered), template.policy.pool_by), phases=freeze_mapping(phases),
        overrides=kept_ov, generated_at=new.generated_at, solver=new.solver, coverage=template.coverage,
        fingerprint=fingerprint(replace(template, employees=employees)))
    dropped: list[Override] = []
    kept = 0
    if keep_overrides:
        for o in (o for o in roster.overrides if o.employee_id not in {e.employee_id for e in keep}):
            if o.employee_id not in by_id:
                dropped.append(o)
                continue
            cand, _ = apply_changes(merged, [(o.employee_id, o.week_start, o.shift)], o.reason)
            if cand is None:
                dropped.append(o)
            else:
                merged, kept = cand, kept + 1
    rep = validate_roster(merged)
    status = "OK" if rep.ok else "INVALID"
    out = GenerationResult(status, merged, rep, res.diagnostics, res.timings)
    return Regeneration(out, names, dropped, kept + len(kept_ov))


@dataclass(frozen=True)
class Comparison:
    shortage_before: int
    shortage_after: int
    new_shortages: list[tuple[str, date, str, int]]  # group, date, shift, gap
    resolved_shortages: list[tuple[str, date, str, int]]
    changed: list[tuple[str, str, date, str, str]]  # id, name, date, code before, code after
    hours_delta: dict[str, float]  # employee_id -> planned hours after - before (non-zero only)
    errors_before: int
    errors_after: int
    employees_added: list[str]
    employees_removed: list[str]


def compare_rosters(a: Roster, ra: ValidationReport, b: Roster, rb: ValidationReport) -> Comparison:
    from .analytics import employee_totals
    ga = {(g.group, g.on_date, g.shift): g.gap for g in ra.soft_gaps if g.gap > 0}
    gb = {(g.group, g.on_date, g.shift): g.gap for g in rb.soft_gaps if g.gap > 0}
    new = [(k[0], k[1], k[2], v) for k, v in sorted(gb.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2]))
           if k not in ga or v > ga[k]]
    res = [(k[0], k[1], k[2], v) for k, v in sorted(ga.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2]))
           if k not in gb or gb[k] < v]
    ia, ib = {e.employee_id: e for e in a.employees}, {e.employee_id: e for e in b.employees}
    changed, hours = [], {}
    for eid in sorted(set(ia) & set(ib)):
        ca, cb = a.codes[eid], b.codes[eid]
        for d in a.dates:
            if d in set(b.dates):
                x, y = ca[(d - a.info.first).days], cb[(d - b.info.first).days]
                if x != y:
                    changed.append((eid, ib[eid].name, d, x, y))
        dh = employee_totals(b, eid).hours - employee_totals(a, eid).hours
        if abs(dh) > 1e-9:
            hours[eid] = round(dh, 2)
    return Comparison(ra.total_soft_gap_units, rb.total_soft_gap_units, new, res, changed, hours,
                      len(ra.errors), len(rb.errors), sorted(set(ib) - set(ia)), sorted(set(ia) - set(ib)))


def cells_to_edit(roster: Roster, cells: Iterable[tuple[str, date, str]]
                  ) -> tuple[list[Change], dict[str, set[date]], list[str]]:
    """Translate "this roster cell should read CODE" into engine operations.

    The engine plans one shift per Monday-week (rotation rules), so S1/S2/S3 on any day sets that person's week;
    LV marks that day as leave. Anything else (WO, NA, XO, S2A) is derived by the rules and is reported as skipped."""
    changes: dict[tuple[str, date], Shift] = {}
    leave: dict[str, set[date]] = {}
    skipped: list[str] = []
    known = {e.employee_id for e in roster.employees}
    for eid, d, code in cells:
        code = code.strip().upper()
        if eid not in known or d not in set(roster.dates):
            skipped.append(f"{eid} {d}: outside this roster")
        elif code in ("S1", "S2", "S3"):
            changes[(eid, d - timedelta(days=d.weekday()))] = Shift(code)
        elif code == LV:
            leave.setdefault(eid, set()).add(d)
        else:
            skipped.append(f"{eid} {d}: '{code}' is derived by the rules and cannot be set by hand")
    return [(e, m, s) for (e, m), s in sorted(changes.items())], leave, skipped


def apply_edit(roster: Roster, *, changes: Iterable[Change] = (), leave_add: dict[str, set[date]] | None = None,
               leave_remove: dict[str, set[date]] | None = None, reason: str = "") -> tuple[Roster | None, ValidationReport]:
    """Weekly-shift changes and leave edits applied together and validated once (all or nothing)."""
    changes = list(changes)
    if changes and not reason.strip():
        raise ValueError("A reason is required for a manual change.")
    leave_add, leave_remove = leave_add or {}, leave_remove or {}
    emps, codes = [], dict(roster.codes)
    all_ws = {k: dict(v) for k, v in roster.week_shifts.items()}
    now = datetime.now().astimezone()
    ovs = []
    touched = set(leave_add) | set(leave_remove)
    for eid, monday, shift in changes:
        all_ws.setdefault(eid, {})[monday] = shift
        ovs.append(Override(eid, monday, shift, reason.strip(), now))
        touched.add(eid)
    for e in roster.employees:
        if e.employee_id in touched:
            e = replace(e, leave_dates=(e.leave_dates | leave_add.get(e.employee_id, set())) - leave_remove.get(e.employee_id, set()))
            codes[e.employee_id] = build_codes(e, roster.dates, all_ws.get(e.employee_id, {}), roster.policy)
        emps.append(e)
    cand = replace(roster, employees=tuple(emps), codes=freeze_mapping(codes),
                   week_shifts=freeze_mapping({k: freeze_mapping(v) for k, v in all_ws.items()}),
                   overrides=roster.overrides + tuple(ovs))
    rep = validate_roster(cand)
    return (cand if rep.ok else None), rep
