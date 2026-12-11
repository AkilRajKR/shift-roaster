"""Decision-support analytics: import summary, coverage heatmap, KPI drill-down, Smart Fix, fairness.

Everything is computed from the actual roster / import result (no constants, no scores). Smart Fix is deterministic:
candidates are ranked by measurable keys and each proposal is verified by the independent validator before it is shown.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median

from ..domain.employee import Employee, norm_key
from ..domain.policies import PoolBy
from ..domain.roster import Roster
from ..domain.shift import LV, NA, WO, WORK_CODES, XO, Shift
from ..excel.reader import ImportResult
from ..scheduling.validator import ValidationReport, validate_roster
from . import analytics
from .ops import Change, apply_changes

# ------------------------------------------------------------------ import summary


@dataclass(frozen=True)
class ImportSummary:
    total_records: int
    valid: int
    invalid: int
    duplicates: int
    locations: int
    teams: int
    restricted: int


_ADVICE = (
    ("duplicate", "Remove or renumber one of the duplicate rows (each Employee ID must be unique)."),
    ("missing", "Fill in the missing value in the Excel file (Employee Name and Team are mandatory)."),
    ("employee id", "Give the employee a unique ID, or leave the ID blank so the app can generate one."),
    ("date", "Use a real date such as 2026-12-31 (and check start is not after end)."),
    ("shift", "Use only S1, S2 or S3 for shifts."),
    ("empty", "Delete the empty row or fill it in."),
)


def advice_for(message: str) -> str:
    low = message.lower()
    if low.startswith("fixed."):
        return "Nothing to do: it was fixed automatically. Edit the Excel file too if you want it to match."
    if low.startswith("set aside"):
        return "This row is not scheduled. Correct the value in the Excel file and choose the workbook again to include it."
    for key, text in _ADVICE:
        if key in low:
            return text
    return "Correct the value in the Excel file and choose the workbook again."


def import_summary(imp: ImportResult) -> ImportSummary:
    bad_rows = {(i.sheet, i.row) for i in imp.errors} | {
        (i.sheet, i.row) for i in imp.issues if i.message.startswith("Set aside")}
    dup = {(i.sheet, i.row) for i in imp.issues if "duplicate" in i.message.lower()}
    emps = imp.employees
    return ImportSummary(
        total_records=max(imp.rows_read, len(emps) + len(bad_rows)), valid=len(emps), invalid=len(bad_rows),
        duplicates=len(dup), locations=len({norm_key(e.location) for e in emps if e.location}),
        teams=len({norm_key(e.team) for e in emps}), restricted=sum(1 for e in emps if e.has_restrictions))


def validation_rows(imp: ImportResult) -> list[dict[str, str]]:
    """Searchable validation report: row, column, reason and recommended correction for every issue (none dropped)."""
    return [{"severity": i.severity, "sheet": i.sheet, "row": str(i.row), "column": i.column, "reason": i.message,
             "fix": advice_for(i.message)} for i in imp.issues]


# ----------------------------------------------------------------------- heatmap
GREEN, YELLOW, RED, BLUE, GREY = "GREEN", "YELLOW", "RED", "BLUE", "GREY"


@dataclass(frozen=True)
class HeatThresholds:
    minor_gap: int = 1  # shortage of up to this many people is a warning (yellow); more is critical (red)
    excess_margin: int = 0  # staffed above required + margin is excess (blue)


@dataclass(frozen=True)
class HeatCell:
    group: str
    team: str
    location: str
    when: date  # the date, or the Monday for week level
    shift: str
    required: int | None
    assigned: int
    status: str
    hard_violation: bool = False

    @property
    def difference(self) -> int | None:
        return None if self.required is None else self.assigned - self.required

    @property
    def text(self) -> str:
        if self.required is None:
            return "n/a"
        return f"{self.assigned}/{self.required}"


def _status(required: int | None, assigned: int, hard: bool, th: HeatThresholds) -> str:
    if required is None:
        return GREY
    if hard or required - assigned > th.minor_gap:
        return RED
    if assigned < required:
        return YELLOW
    if assigned > required + th.excess_margin:
        return BLUE
    return GREEN


def heatmap(roster: Roster, level: str = "date", *, team: str | None = None, location: str | None = None,
            shift: str | None = None, thresholds: HeatThresholds | None = None) -> list[HeatCell]:
    """Coverage cells per pool x shift x (date | week). Requirement n/a (no explicit rule and nothing to balance) = grey."""
    th = thresholds or HeatThresholds()
    rows = analytics.coverage_rows(roster)
    cells: list[HeatCell] = []
    buckets: dict[tuple, list] = defaultdict(list)
    for r in rows:
        if team and norm_key(r.team) != norm_key(team):
            continue
        if location and r.location != "*" and norm_key(r.location) != norm_key(location):
            continue
        for i, s in enumerate(("S1", "S2", "S3")):
            if shift and shift != s:
                continue
            buckets[(r.group, r.team, r.location, r.monday if level == "week" else r.on_date, s)].append((r, i))
    for (grp, tm, loc, when, s), items in buckets.items():
        weekday = [(r, i) for r, i in items if r.on_date.weekday() < 5 and r.target[i] is not None]
        if not weekday:
            cells.append(HeatCell(grp, tm, loc, when, s, None, max((r.counts[i] for r, i in items), default=0), GREY))
            continue
        # worst weekday of the week (for level=date there is exactly one)
        r, i = min(weekday, key=lambda ri: ri[0].counts[ri[1]] - (ri[0].target[ri[1]] or 0))
        req = r.target[i]
        hard = any(rr.hard_violation(ii) for rr, ii in weekday)
        cells.append(HeatCell(grp, tm, loc, when, s, req, r.counts[i], _status(req, r.counts[i], hard, th), hard))
    cells.sort(key=lambda c: (c.team.casefold(), c.location.casefold(), c.shift, c.when))
    return cells


# ------------------------------------------------------------------- employees
def _members(roster: Roster, cell: HeatCell | tuple[str, str]) -> list[Employee]:
    team, loc = (cell.team, cell.location) if isinstance(cell, HeatCell) else cell
    pooled = roster.policy.pool_by == PoolBy.TEAM or loc == "*"
    return [e for e in roster.employees
            if norm_key(e.team) == norm_key(team) and (pooled or norm_key(e.location) == norm_key(loc))]


def _week_shift(roster: Roster, eid: str, monday: date) -> Shift | None:
    return analytics.observed_week_shifts(roster, eid).get(monday)


def eligible_replacements(roster: Roster, cell: HeatCell) -> list[Employee]:
    """Same-pool employees who can legally be on the cell's shift: not already on it, eligible for it, employed that week."""
    idx = Shift(cell.shift)
    monday = cell.when - timedelta(days=cell.when.weekday())
    out = []
    for e in _members(roster, cell):
        cur = _week_shift(roster, e.employee_id, monday)
        if cur is None or cur == idx or idx not in e.eligible_shifts:
            continue
        if e.available_on(cell.when) or cell.when.weekday() >= 5:
            out.append(e)
    return out


# ---------------------------------------------------------------------- Smart Fix
@dataclass(frozen=True)
class Recommendation:
    employee_id: str
    name: str
    group: str
    monday: date
    from_shift: str
    to_shift: str
    gap_before: int  # total soft shortage units in the roster
    gap_after: int
    weeks_on_target_shift: int  # rotation fairness: weeks this person already worked the shift being added
    planned_hours: float
    explanation: str

    @property
    def change(self) -> Change:
        return (self.employee_id, self.monday, Shift(self.to_shift))


@dataclass(frozen=True)
class Shortage:
    group: str
    team: str
    location: str
    monday: date
    shift: str
    gap: int  # worst weekday shortage that week


def shortages(roster: Roster) -> list[Shortage]:
    out: dict[tuple, Shortage] = {}
    for r in analytics.coverage_rows(roster):
        if r.on_date.weekday() >= 5:
            continue
        for i, s in enumerate(("S1", "S2", "S3")):
            g = r.shortage(i)
            if g > 0:
                k = (r.group, r.monday, s)
                if k not in out or g > out[k].gap:
                    out[k] = Shortage(r.group, r.team, r.location, r.monday, s, g)
    return sorted(out.values(), key=lambda x: (-x.gap, x.group.casefold(), x.monday, x.shift))


def _weeks_on(roster: Roster, eid: str, shift: Shift) -> int:
    prev = roster.history.get(eid)
    n = prev.counts[shift.idx] if prev else 0
    return n + sum(1 for s in analytics.observed_week_shifts(roster, eid).values() if s == shift)


def smart_fix(roster: Roster, *, max_shortages: int = 40, per_shortage: int = 3,
              baseline: ValidationReport | None = None,
              only: tuple[str, date, str] | None = None) -> list[Recommendation]:
    """Deterministic, verified recommendations: move one person's whole week to the short shift.

    A candidate must (a) be eligible for that shift, (b) come from a shift that is above its own target that week (so one
    shortage is not swapped for another), and (c) pass the independent validator with zero hard errors AND strictly fewer
    total shortage units. Ranking keys: fewer resulting shortage units, fewer warnings, fewest weeks already on the
    target shift (rotation fairness), then lowest planned hours (workload)."""
    base = baseline or validate_roster(roster)
    base_units = base.total_soft_gap_units
    rows = analytics.coverage_rows(roster)
    by_week: dict[tuple[str, date], dict[str, tuple[int, int]]] = {}
    for r in rows:  # (counts, targets) of the week's first weekday, per group
        if r.on_date.weekday() < 5 and (r.group, r.monday) not in by_week:
            by_week[(r.group, r.monday)] = {s: (r.counts[i], r.target[i] or 0) for i, s in enumerate(("S1", "S2", "S3"))}
    recs: list[Recommendation] = []
    todo = [x for x in shortages(roster) if only is None or (x.group, x.monday, x.shift) == only]
    for sh in todo[:max_shortages]:
        lvl = by_week.get((sh.group, sh.monday), {})
        members = _members(roster, (sh.team, sh.location))
        target = Shift(sh.shift)
        cands = []
        for e in members:
            cur = _week_shift(roster, e.employee_id, sh.monday)
            if cur is None or cur == target or target not in e.eligible_shifts:
                continue
            c_now, c_tgt = lvl.get(cur.value, (0, 0))
            if c_now <= c_tgt and c_tgt:
                continue  # donor shift would drop below its own target
            cands.append((_weeks_on(roster, e.employee_id, target), analytics.employee_totals(roster, e.employee_id).hours,
                          e.employee_id, cur, e))
        cands.sort(key=lambda c: (c[0], c[1], c[2]))
        found = 0
        for weeks_on, hours, eid, cur, e in cands:
            if found >= per_shortage:
                break
            cand, rep = apply_changes(roster, [(eid, sh.monday, target)], "Smart Fix preview")
            if cand is None or rep.total_soft_gap_units >= base_units:
                continue
            found += 1
            recs.append(Recommendation(
                eid, e.name, sh.group, sh.monday, cur.value, sh.shift, base_units, rep.total_soft_gap_units, weeks_on, hours,
                f"{sh.group}: {sh.shift} is short by {sh.gap} in the week of {sh.monday:%d %b}. Moving {e.name} from "
                f"{cur.value} to {sh.shift} is allowed by all hard rules, removes "
                f"{base_units - rep.total_soft_gap_units} shortage unit(s), and {e.name} has worked {sh.shift} "
                f"{weeks_on} week(s) so far."))
    recs.sort(key=lambda r: (r.gap_after, r.weeks_on_target_shift, r.planned_hours, r.employee_id))
    return recs


def apply_recommendations(roster: Roster, recs: list[Recommendation]) -> tuple[Roster, list[Recommendation], list[Recommendation]]:
    """Apply compatible recommendations one by one; each is re-validated against the roster as it now stands."""
    applied: list[Recommendation] = []
    skipped: list[Recommendation] = []
    cur = roster
    for rec in recs:
        base = validate_roster(cur).total_soft_gap_units
        cand, rep = apply_changes(cur, [rec.change], f"Smart Fix: {rec.from_shift}->{rec.to_shift} week of {rec.monday}")
        if cand is not None and rep.total_soft_gap_units < base:
            cur = cand
            applied.append(rec)
        else:
            skipped.append(rec)
    return cur, applied, skipped


# ------------------------------------------------------------------- leave impact
@dataclass(frozen=True)
class LeaveImpact:
    new_shortages: list[tuple[str, date, str, int]]
    replacements: list[Recommendation]
    errors: list[str]


def leave_impact(roster: Roster, employee_ids: list[str], dates: list[date]) -> LeaveImpact:
    """What would this leave do to coverage, and who could cover it? (nothing is changed)"""
    from .ops import apply_leave, compare_rosters
    base = validate_roster(roster)
    cand, rep = apply_leave(roster, employee_ids, dates)
    if cand is None:
        return LeaveImpact([], [], [i.message for i in rep.errors][:5])
    cmp = compare_rosters(roster, base, cand, rep)
    return LeaveImpact(cmp.new_shortages, smart_fix(cand, baseline=rep, max_shortages=10), [])


# --------------------------------------------------------------------- fairness
@dataclass(frozen=True)
class FairnessRow:
    group: str
    people: int
    hours_min: float
    hours_max: float
    night_min: int  # S3 weeks (incl. carried-forward history)
    night_max: int
    max_consecutive_days: int
    outliers: list[str]
    note: str


def _max_run(codes: tuple[str, ...]) -> int:
    best = run = 0
    for c in codes:
        run = run + 1 if c in WORK_CODES or c == XO else 0
        best = max(best, run)
    return best


def fairness(roster: Roster) -> list[FairnessRow]:
    """Compare people only with eligible peers: those with a fixed shift, restricted shifts or leave are explained, not
    flagged. Night weeks include the previous month's rotation history."""
    out = []
    pools: dict[str, list[Employee]] = defaultdict(list)
    for e in roster.employees:
        pools[e.team if roster.policy.pool_by == PoolBy.TEAM else f"{e.team} / {e.location}"].append(e)
    for grp, members in sorted(pools.items(), key=lambda kv: kv[0].casefold()):
        peers = [e for e in members if not e.has_restrictions]
        explained = len(members) - len(peers)
        base = peers or members
        hrs = {e.employee_id: analytics.employee_totals(roster, e.employee_id).hours for e in base}
        night = {e.employee_id: _weeks_on(roster, e.employee_id, Shift.S3) for e in base}
        med = median(hrs.values())
        outl = [f"{e.name}: {hrs[e.employee_id]:g} h vs group median {med:g} h" for e in base
                if abs(hrs[e.employee_id] - med) > 9.25]
        note = (f"{explained} person(s) with a fixed shift, restriction, leave or part-month dates are not compared."
                if explained else "All members are comparable peers.")
        out.append(FairnessRow(grp, len(members), min(hrs.values()), max(hrs.values()), min(night.values()),
                               max(night.values()), max(_max_run(roster.codes[e.employee_id]) for e in members), outl, note))
    return out


# ------------------------------------------------------------------- KPI drill-down
@dataclass(frozen=True)
class Kpi:
    key: str
    label: str
    value: str
    headers: tuple[str, ...] = ()
    rows: list[tuple] = field(default_factory=list)


def kpis(roster: Roster, report: ValidationReport) -> dict[str, Kpi]:
    """Every figure comes from the roster; each KPI that can be acted on carries its drill-down rows."""
    emps = roster.employees
    tot = {e.employee_id: analytics.employee_totals(roster, e.employee_id) for e in emps}
    on_leave = [e for e in emps if LV in roster.codes[e.employee_id]]
    assigned = [e for e in emps if tot[e.employee_id].workdays > 0]
    unassigned = [e for e in emps if tot[e.employee_id].workdays == 0]
    rows = analytics.coverage_rows(roster)
    under, over = [], []
    for r in rows:
        if r.on_date.weekday() >= 5:
            continue
        for i, s in enumerate(("S1", "S2", "S3")):
            t = r.target[i]
            if t is None:
                continue
            if r.counts[i] < t:
                under.append((r.team, r.location, f"{r.on_date:%Y-%m-%d}", s, t, r.counts[i], t - r.counts[i]))
            elif r.counts[i] > t:
                over.append((r.team, r.location, f"{r.on_date:%Y-%m-%d}", s, t, r.counts[i], r.counts[i] - t))
    req, got = analytics.coverage_totals(rows)
    hours = [t.hours for t in tot.values()]
    nights = sum(t.s3 for t in tot.values())
    leave_rows = [(e.employee_id, e.name, e.team, e.location, sum(1 for c in roster.codes[e.employee_id] if c == LV))
                  for e in on_leave]
    unasg_rows = []
    for e in unassigned:
        c = roster.codes[e.employee_id]
        why = ("not active" if not e.active else "not employed in this month" if all(x == NA for x in c)
               else "on leave all month" if all(x in (LV, WO, NA) for x in c) and LV in c else "no shift was allocated")
        unasg_rows.append((e.employee_id, e.name, e.team, e.location, why))
    viol = [(i.code, i.message, i.employee_id, f"{i.on_date:%Y-%m-%d}" if i.on_date else "") for i in report.errors]
    viol += [(i.code, i.message, i.employee_id, f"{i.on_date:%Y-%m-%d}" if i.on_date else "") for i in report.warnings]
    pct = f"{100 * got / req:.1f}%" if req else "n/a"
    shift_tot = [sum(getattr(t, k) for t in tot.values()) for k in ("s1", "s2", "s3")]
    by_team: dict[str, int] = defaultdict(int)
    by_loc: dict[str, int] = defaultdict(int)
    for e in emps:
        by_team[e.team] += 1
        by_loc[e.location or "(none)"] += 1
    K = Kpi
    return {k.key: k for k in [
        K("employees", "Employees", str(len(emps)), ("Team", "Employees"), sorted(by_team.items())),
        K("active", "Active", str(sum(e.active for e in emps))),
        K("leave", "On leave", str(len(on_leave)), ("ID", "Name", "Team", "Location", "Leave days"), leave_rows),
        K("assigned", "Assigned", str(len(assigned))),
        K("unassigned", "Unassigned", str(len(unassigned)), ("ID", "Name", "Team", "Location", "Why"), unasg_rows),
        K("coverage", "Coverage", pct, ("Team", "Location", "Date", "Shift", "Required", "Assigned", "Short"), under),
        K("under", "Understaffed", str(len(under)), ("Team", "Location", "Date", "Shift", "Required", "Assigned", "Short"), under),
        K("over", "Overstaffed", str(len(over)), ("Team", "Location", "Date", "Shift", "Required", "Assigned", "Extra"), over),
        K("violations", "Policy findings", str(len(report.errors) + len(report.warnings)),
          ("Rule", "Detail", "Employee", "Date"), viol),
        K("hours", "Planned hours", f"{sum(hours):,.2f}"),
        K("avg_hours", "Avg hours", f"{(sum(hours) / len(hours)) if hours else 0:.2f}"),
        K("nights", "Night weeks", str(nights)),
        K("shifts", "Shift workdays", " / ".join(map(str, shift_tot))),
        K("locations", "Locations", str(len(by_loc)), ("Location", "Employees"), sorted(by_loc.items())),
        K("required", "Required vs assigned", f"{req} / {got}"),
    ]}
