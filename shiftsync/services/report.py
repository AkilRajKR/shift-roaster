"""Monthly analytical report: ONE calculation that feeds the report dialog and the Excel report workbook.

Everything is derived from the canonical roster (+ its independent validation report). Per-employee figures are
computed once per (employee, cell codes) and memoised, so after an edit only the changed employees are recomputed.
The result is a list of sections made of plain tables, so the screen and the workbook can never disagree.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from ..domain.policies import HistoryRecord, PoolBy
from ..domain.roster import Roster
from ..domain.shift import (
    LV,
    SHIFT_DEFS,
    SHIFT_ORDER,
    WO,
    nominal_hours,
    shift_of_code,
)
from ..scheduling.diagnostics import Severity
from ..scheduling.validator import ValidationReport
from . import analytics

NA_TEXT = "n/a"
SHIFT_NAMES = tuple(s.value for s in SHIFT_ORDER)

# validator codes -> report category (everything else is "Scheduling rule")
_CATEGORY = {
    "NOT_ELIGIBLE": "Shift restriction", "XO_NOT_APPROVED": "Shift restriction", "S2A_NOT_APPROVED": "Shift restriction",
    "ROTATION_REPEAT": "Rotation", "ROTATION_STRICT": "Rotation", "WEEK_MIXED": "Rotation", "HISTORY_LOCK": "Rotation",
    "MAX_WEEKLY_HOURS": "Working hours", "MIN_REST": "Working hours", "OVERLAP": "Working hours",
    "WEEKEND_INTERVAL": "Working hours",
    "COVERAGE_MIN": "Staffing", "COVERAGE_MAX": "Staffing",
    "NOT_EMPLOYED": "Employment / leave", "LEAVE_IGNORED": "Employment / leave", "UNEXPLAINED_OFF": "Employment / leave",
}


@dataclass(frozen=True)
class ReportFilter:
    location: str | None = None
    team: str | None = None
    shift: str | None = None  # "S1" | "S2" | "S3"
    week: date | None = None  # Monday of the chosen week

    @property
    def active(self) -> bool:
        return any((self.location, self.team, self.shift, self.week))

    def describe(self) -> str:
        parts = [f"Location: {self.location}" if self.location else "", f"Team: {self.team}" if self.team else "",
                 f"Shift: {self.shift}" if self.shift else "", f"Week of {self.week:%d %b %Y}" if self.week else ""]
        return " · ".join(p for p in parts if p) or "All employees, whole month"


@dataclass(frozen=True)
class Table:
    key: str
    title: str
    headers: tuple[str, ...]
    rows: tuple[tuple, ...]
    note: str = ""
    shift_cols: tuple[int, ...] = ()  # columns holding shift codes / shift counts (coloured in Excel)


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    tables: tuple[Table, ...]
    headline: str = ""  # one-line takeaway shown on the collapsed header


@dataclass(frozen=True)
class Report:
    year: int
    month: int
    filter: ReportFilter
    summary: tuple[tuple[str, str], ...]
    sections: tuple[Section, ...]
    hard_count: int
    soft_count: int
    exceptions: int
    has_comparison: bool

    @property
    def title(self) -> str:
        return date(self.year, self.month, 1).strftime("%B %Y")

    def section(self, key: str) -> Section | None:
        return next((s for s in self.sections if s.key == key), None)

    def table(self, key: str) -> Table | None:
        for s in self.sections:
            for t in s.tables:
                if t.key == key:
                    return t
        return None


# ------------------------------------------------------------ per-employee facts
@dataclass(frozen=True)
class WeekStat:
    counts: tuple[int, int, int]
    wo: int
    leave: int
    hours: float

    @property
    def workdays(self) -> int:
        return sum(self.counts)


@dataclass(frozen=True)
class EmpFacts:
    weeks: dict[date, WeekStat]
    observed: dict[date, str]  # Monday -> shift code visible in the cells


def _facts(roster: Roster, eid: str) -> EmpFacts:
    alt = roster.policy.friday_alt_end
    acc: dict[date, list] = {}
    for d, code in zip(roster.dates, roster.codes[eid], strict=True):
        a = acc.setdefault(d - timedelta(days=d.weekday()), [[0, 0, 0], 0, 0, 0.0])
        sh = shift_of_code(code)
        if sh is not None:
            a[0][sh.idx] += 1
            a[3] += nominal_hours(code, alt)
        elif code == WO:
            a[1] += 1
        elif code == LV:
            a[2] += 1
    weeks = {m: WeekStat((a[0][0], a[0][1], a[0][2]), a[1], a[2], round(a[3], 4)) for m, a in acc.items()}
    obs = {m: s.value for m, s in analytics.observed_week_shifts(roster, eid).items()}
    return EmpFacts(weeks, obs)


class ReportMemo:
    """Keeps per-employee facts between edits: an entry is reused while the employee's cells are unchanged."""

    def __init__(self) -> None:
        self._facts: dict[str, tuple[tuple[str, ...], EmpFacts]] = {}
        self.hits = 0
        self.misses = 0

    def facts(self, roster: Roster, eid: str) -> EmpFacts:
        codes = roster.codes[eid]
        hit = self._facts.get(eid)
        if hit is not None and hit[0] == codes:
            self.hits += 1
            return hit[1]
        self.misses += 1
        f = _facts(roster, eid)
        self._facts[eid] = (codes, f)
        return f


# ------------------------------------------------------------------- helpers
def _week_label(wb) -> str:
    base = f"{wb.dates[0]:%d %b} – {wb.dates[-1]:%d %b}"
    return f"{base} (partial, {len(wb.dates)} days)" if wb.is_partial else base


def _fmt_hours(h: float) -> float:
    return round(h, 2)  # a real number: Excel can sort and sum it; the screen formats it


def _prev_hist_shift(roster: Roster, eid: str) -> str | None:
    h: HistoryRecord | None = roster.history.get(eid)
    return h.shift.value if h else None


def _sequence(roster: Roster, eid: str, f: EmpFacts) -> str:
    seq = [f.observed[m] for m in sorted(f.observed)]
    prev = _prev_hist_shift(roster, eid)
    head = f"(before: {prev}) " if prev else ""
    return head + " → ".join(seq) if seq else "–"


def _ranges(days: list[date]) -> str:
    """Consecutive dates collapsed: '03 Dec – 05 Dec, 09 Dec'."""
    out, start, prev = [], days[0], days[0]
    for d in days[1:] + [None]:  # type: ignore[list-item]
        if d is not None and (d - prev).days == 1:
            prev = d
            continue
        out.append(f"{start:%d %b}" if start == prev else f"{start:%d %b} – {prev:%d %b}")
        if d is not None:
            start = prev = d
    return ", ".join(out)


def _issue_group(i) -> str:
    return "Hard rule" if i.severity == Severity.ERROR else "Soft / advisory"


def build_report(roster: Roster, report: ValidationReport, prev: Roster | None = None,
                 flt: ReportFilter | None = None, memo: ReportMemo | None = None,
                 rows: list[analytics.CoverageRow] | None = None) -> Report:
    flt = flt or ReportFilter()
    memo = memo or ReportMemo()
    info = roster.info
    pooled = roster.policy.pool_by == PoolBy.TEAM
    weeks = [w for w in info.weeks if flt.week is None or w.monday == flt.week]
    week_set = {w.monday for w in weeks}
    dates_in = {d for w in weeks for d in w.dates}
    sel_shift = SHIFT_NAMES.index(flt.shift) if flt.shift else None

    emps = [e for e in roster.employees
            if (flt.team is None or e.team == flt.team) and (flt.location is None or e.location == flt.location)]
    ids = {e.employee_id for e in emps}
    facts = {e.employee_id: memo.facts(roster, e.employee_id) for e in emps}
    if flt.shift:  # keep employees who work the chosen shift in the chosen period
        keep = {i for i, f in facts.items()
                if any(f.weeks[m].counts[sel_shift or 0] for m in f.weeks if m in week_set)}
        emps = [e for e in emps if e.employee_id in keep]
        ids = keep

    def stat(eid: str) -> tuple[list[int], int, int, float]:
        c, wo, lv, h = [0, 0, 0], 0, 0, 0.0
        for m, ws in facts[eid].weeks.items():
            if m in week_set:
                for i in range(3):
                    c[i] += ws.counts[i]
                wo += ws.wo
                lv += ws.leave
                h += ws.hours
        return c, wo, lv, h

    stats = {e.employee_id: stat(e.employee_id) for e in emps}
    if rows is None:
        rows = analytics.coverage_rows(roster)
    cov = [r for r in rows if r.on_date in dates_in and (flt.team is None or r.team == flt.team)
           and (flt.location is None or pooled or r.location == flt.location)]
    cov_na = pooled and flt.location is not None  # a team-wide requirement cannot be split by location
    wk_days = [d for d in info.dates if d.weekday() < 5 and d in dates_in]

    def shifts_idx():
        return [sel_shift] if sel_shift is not None else [0, 1, 2]

    # ----------------------------------------------------------- A. summary
    assigned = [e for e in emps if sum(stats[e.employee_id][0]) > 0]
    unassigned = [e for e in emps if sum(stats[e.employee_id][0]) == 0]
    req, got = analytics.coverage_totals(cov)
    explicit = not roster.coverage.is_empty
    if cov_na or not req:
        coverage_txt = NA_TEXT if cov_na else "Cannot be evaluated (no requirement available)"
    else:
        coverage_txt = f"{100 * got / req:.1f}% ({got} of {req} required places covered)"
        if not explicit:
            coverage_txt += " – against the balanced default target"
    issues = [i for i in report.issues
              if (not i.employee_id or i.employee_id in {e.employee_id for e in emps} or not (flt.team or flt.location))
              and (i.on_date is None or i.on_date in dates_in)]
    hard = [i for i in issues if i.severity == Severity.ERROR]
    soft = [i for i in issues if i.severity != Severity.ERROR]
    rot_exc = [x for x in report.rotation_exceptions if x[0] in ids and (x[1] in week_set or flt.week is None)]
    overrides = [o for o in roster.overrides if o.employee_id in ids and (flt.week is None or o.week_start in week_set)]
    gaps = [g for g in report.soft_gaps if g.gap > 0 and g.on_date in dates_in and
            (flt.team is None or g.group.split(" / ")[0] == flt.team)]
    exceptions = len(hard) + len(soft) + len(rot_exc) + len(overrides)
    summary = (
        ("Reporting period", info.first.strftime("%B %Y") + (f" · week of {flt.week:%d %b}" if flt.week else "")),
        ("Total employees", str(len(emps))),
        ("Active employees", str(sum(1 for e in emps if e.active))),
        ("Locations", str(len({e.location for e in emps}))),
        ("Teams", str(len({e.team for e in emps}))),
        ("Working days", str(len(wk_days))),
        ("Assigned employees", str(len(assigned))),
        ("Unassigned employees", str(len(unassigned))),
        ("Overall staffing coverage", coverage_txt),
        ("Scheduling exceptions", str(exceptions)),
    )

    # ------------------------------------------------------------ B. shifts
    shift_rows = []
    for i in shifts_idx():
        s = SHIFT_ORDER[i]
        req_i = sum(r.target[i] or 0 for r in cov if r.on_date.weekday() < 5 and r.target[i] is not None)
        got_i = sum(r.counts[i] for r in cov if r.on_date.weekday() < 5 and r.target[i] is not None)
        short_i = sum(r.shortage(i) for r in cov if r.on_date.weekday() < 5)
        extra_i = sum(max(0, r.counts[i] - (r.target[i] or 0)) for r in cov
                      if r.on_date.weekday() < 5 and r.target[i] is not None)
        have_req = any(r.target[i] is not None for r in cov if r.on_date.weekday() < 5) and not cov_na
        days_i = sum(stats[e.employee_id][0][i] for e in emps)
        who = sum(1 for e in emps if stats[e.employee_id][0][i] > 0)
        hrs = sum(stats[e.employee_id][0][i] * nominal_hours(s.value) for e in emps)
        shift_rows.append((s.value, f"{SHIFT_DEFS[s].label} {SHIFT_DEFS[s].text}", who, days_i,
                           round(days_i / len(wk_days), 1) if wk_days else 0,
                           req_i if have_req else NA_TEXT, got_i if have_req else NA_TEXT,
                           short_i if have_req else NA_TEXT, extra_i if have_req else NA_TEXT, _fmt_hours(hrs)))
    t_shift = Table("shift_summary", "Shift summary",
                    ("Shift", "Timing", "Employees assigned", "Monthly assignments (shift-days)", "Avg per working day",
                     "Required", "Assigned", "Shortage", "Excess", "Planned hours"),
                    tuple(shift_rows), "Required, shortage and excess are summed over working days and teams.", (0,))
    daily: dict[date, list[int]] = defaultdict(lambda: [0, 0, 0])
    for r in cov:
        for i in range(3):
            daily[r.on_date][i] += r.counts[i]
    t_daily = Table("shift_daily", "Daily allocation (employees on each shift)",
                    ("Date", "Day") + tuple(SHIFT_NAMES[i] for i in shifts_idx()),
                    tuple((d, f"{d:%a}") + tuple(daily[d][i] for i in shifts_idx()) for d in sorted(daily)),
                    shift_cols=tuple(range(2, 2 + len(shifts_idx()))))
    wk_rows = []
    for w in weeks:
        wk_rows.append((_week_label(w),) + tuple(
            sum(1 for e in emps if facts[e.employee_id].weeks.get(w.monday, WeekStat((0, 0, 0), 0, 0, 0)).counts[i] > 0)
            for i in shifts_idx()))
    t_weekly_alloc = Table("shift_weekly", "Weekly allocation (employees on each shift)",
                           ("Week",) + tuple(SHIFT_NAMES[i] for i in shifts_idx()), tuple(wk_rows),
                           shift_cols=tuple(range(1, 1 + len(shifts_idx()))))
    sec_shift = Section("shifts", "Shift-wise analysis", (t_shift, t_weekly_alloc, t_daily),
                        f"{sum(r[3] for r in shift_rows)} shift assignments")

    # ---------------------------------------------------------- C. locations
    by_loc: dict[str, list] = defaultdict(list)
    for e in emps:
        by_loc[e.location or "(none)"].append(e)
    loc_rows, team_rows = [], []
    short_by_loc: dict[str, int] = defaultdict(int)
    if not pooled:
        for r in cov:
            short_by_loc[r.location or "(none)"] += sum(r.shortage(i) for i in range(3)) if r.on_date.weekday() < 5 else 0
    for loc in sorted(by_loc, key=str.casefold):
        members = by_loc[loc]
        sums = [sum(stats[e.employee_id][0][i] for e in members) for i in range(3)]
        on_leave = [e for e in members if stats[e.employee_id][2] > 0]
        avail = [e for e in members if e.active and sum(stats[e.employee_id][0]) > 0]
        loc_rows.append((loc, len(members), sums[0], sums[1], sums[2], len(avail), len(on_leave),
                         sum(stats[e.employee_id][2] for e in members),
                         (short_by_loc[loc] if not pooled else "n/a (set per team)"),
                         _fmt_hours(sum(stats[e.employee_id][3] for e in members))))
        by_team: dict[str, list] = defaultdict(list)
        for e in members:
            by_team[e.team].append(e)
        for t in sorted(by_team, key=str.casefold):
            tm = by_team[t]
            team_rows.append((loc, t, len(tm), sum(sum(stats[e.employee_id][0]) for e in tm),
                              sum(stats[e.employee_id][0][0] for e in tm), sum(stats[e.employee_id][0][1] for e in tm),
                              sum(stats[e.employee_id][0][2] for e in tm),
                              _fmt_hours(sum(stats[e.employee_id][3] for e in tm))))
    t_loc = Table("location_summary", "Location summary",
                  ("Location", "Employees", "S1 days", "S2 days", "S3 days", "Available employees", "Employees on leave",
                   "Leave days", "Coverage shortage (places)", "Planned hours"), tuple(loc_rows),
                  "Available = active employees with at least one shift in the period." + (
                      " Coverage requirements are set per team, so shortages are shown in the team table below."
                      if pooled else ""), (2, 3, 4))
    t_team = Table("location_teams", "Team-wise allocation by location",
                   ("Location", "Team", "Employees", "Shift-days", "S1 days", "S2 days", "S3 days", "Planned hours"),
                   tuple(team_rows), shift_cols=(4, 5, 6))
    tabs_c = [t_loc, t_team]
    if pooled:
        tm_short: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for r in cov:
            if r.on_date.weekday() < 5:
                tm_short[r.team][0] += sum(r.target[i] or 0 for i in range(3))
                tm_short[r.team][1] += sum(r.shortage(i) for i in range(3))
        if tm_short and not cov_na:
            tabs_c.append(Table("team_shortage", "Team coverage shortages (team-wide requirement)",
                                ("Team", "Required places", "Short places"),
                                tuple((t, a, b) for t, (a, b) in sorted(tm_short.items(), key=lambda kv: kv[0].casefold()))))
    sec_loc = Section("locations", "Location-wise analysis", tuple(tabs_c), f"{len(by_loc)} location(s)")

    # ------------------------------------------------------------ D. employees
    ex_by_emp: dict[str, list[str]] = defaultdict(list)
    for i in issues:
        if i.employee_id:
            ex_by_emp[i.employee_id].append(f"{i.code}{f' {i.on_date:%d %b}' if i.on_date else ''}")
    for eid, mon, why in rot_exc:
        ex_by_emp[eid].append(f"Rotation: {why} (week of {mon:%d %b})")
    for o in overrides:
        ex_by_emp[o.employee_id].append(f"Manual {o.shift.value} week of {o.week_start:%d %b}")
    emp_rows = []
    for e in emps:
        c, wo, lv, h = stats[e.employee_id]
        parts = [f"{SHIFT_NAMES[i]}×{c[i]}" for i in range(3) if c[i]]
        emp_rows.append((e.employee_id, e.name, e.location, e.team, ", ".join(parts) or "–", sum(c), _fmt_hours(h),
                         c[2], lv, wo, _sequence(roster, e.employee_id, facts[e.employee_id]),
                         "; ".join(ex_by_emp.get(e.employee_id, [])) or "–"))
    t_emp = Table("employees", "Employee report",
                  ("Employee ID", "Name", "Location", "Team", "Assigned shifts (days)", "Working days", "Planned hours",
                   "Night-shift days", "Leave days", "Weekly offs", "Rotation (weekly shifts)", "Scheduling exceptions"),
                  tuple(emp_rows))
    emp_tabs = [t_emp]
    leave_rows = []
    for e in emps:
        days = [d for d, c in zip(roster.dates, roster.codes[e.employee_id], strict=True) if c == LV and d in dates_in]
        if days:
            leave_rows.append((e.employee_id, e.name, e.location, e.team, len(days), _ranges(days)))
    if leave_rows:
        emp_tabs.append(Table("leave", "Leave", ("Employee ID", "Name", "Location", "Team", "Leave days", "Dates"),
                              tuple(leave_rows)))
    nxt = {h.employee_id: h for h in analytics.next_history(roster)}
    rot_rows = []
    for e in emps:
        carry = nxt.get(e.employee_id)
        earlier = roster.history.get(e.employee_id)
        seq = " → ".join(facts[e.employee_id].observed[m] for m in sorted(facts[e.employee_id].observed)) or "–"
        rot_rows.append((e.employee_id, e.name, e.team,
                         f"{earlier.shift.value} (week of {earlier.week_start:%d %b %Y})" if earlier else "–", seq,
                         f"{carry.shift.value} (week of {carry.week_start:%d %b %Y})" if carry else "–",
                         "/".join(str(x) for x in carry.counts) if carry else "–"))
    emp_tabs.append(Table("rotation_history", "Rotation history",
                          ("Employee ID", "Name", "Team", "Before this month", "Weekly shifts this month",
                           "Carried to next month", "Cumulative weeks S1/S2/S3"), tuple(rot_rows),
                          "The 'carried to next month' column is exactly what the next month continues from."))
    sec_emp = Section("employees", "Employee-level report", tuple(emp_tabs), f"{len(emps)} employee(s)")

    # --------------------------------------------------------------- E. weekly
    wk_main, wk_loc = [], []
    shortage_by_week: dict[date, int] = defaultdict(int)
    for r in cov:
        if r.on_date.weekday() < 5:
            shortage_by_week[r.monday] += sum(r.shortage(i) for i in range(3))
    for w in weeks:
        zero = WeekStat((0, 0, 0), 0, 0, 0)
        ws = [facts[e.employee_id].weeks.get(w.monday, zero) for e in emps]
        changes = 0
        for e in emps:
            obs = facts[e.employee_id].observed
            if w.monday not in obs:
                continue
            prior_weeks = [m for m in obs if m < w.monday]
            before = obs[max(prior_weeks)] if prior_weeks else _prev_hist_shift(roster, e.employee_id)
            if before is not None and before != obs[w.monday]:
                changes += 1
        wk_main.append((_week_label(w), sum(1 for x in ws if x.counts[0]), sum(1 for x in ws if x.counts[1]),
                        sum(1 for x in ws if x.counts[2]), sum(x.leave for x in ws), _fmt_hours(sum(x.hours for x in ws)),
                        changes, NA_TEXT if cov_na or not req else shortage_by_week[w.monday]))
        for loc in sorted(by_loc, key=str.casefold):
            mem = [e for e in by_loc[loc]]
            lw = [facts[e.employee_id].weeks.get(w.monday, zero) for e in mem]
            short = (sum(sum(r.shortage(i) for i in range(3)) for r in cov
                         if r.monday == w.monday and r.location == loc and r.on_date.weekday() < 5)
                     if not pooled else NA_TEXT)
            wk_loc.append((_week_label(w), loc, sum(1 for x in lw if x.counts[0]), sum(1 for x in lw if x.counts[1]),
                           sum(1 for x in lw if x.counts[2]), sum(x.leave for x in lw), short))
    t_wk = Table("weekly", "Week by week",
                 ("Week", "S1 employees", "S2 employees", "S3 employees", "Leave days", "Weekly hours",
                  "Rotation changes", "Staffing shortage (places)"), tuple(wk_main),
                 "Weeks that cross a month boundary only count the days inside this month.", (1, 2, 3))
    t_wkloc = Table("weekly_locations", "Weekly coverage by location",
                    ("Week", "Location", "S1 employees", "S2 employees", "S3 employees", "Leave days", "Shortage (places)"),
                    tuple(wk_loc), "Team-wide requirements cannot be split by location." if pooled else "", (2, 3, 4))
    mat_hdr = ("Employee ID", "Name") + tuple(f"Wk {w.monday:%d %b}" for w in weeks)
    mat = tuple((e.employee_id, e.name) + tuple(facts[e.employee_id].observed.get(w.monday, "–") for w in weeks)
                for e in emps)
    t_mat = Table("weekly_employees", "Weekly shift of each employee", mat_hdr, mat,
                  shift_cols=tuple(range(2, 2 + len(weeks))))
    sec_week = Section("weekly", "Weekly analysis", (t_wk, t_wkloc, t_mat), f"{len(weeks)} week(s)")

    # ---------------------------------------------------------- F. compliance
    comp = []
    name = {e.employee_id: e.name for e in roster.employees}
    for i in sorted(issues, key=lambda x: (x.severity != Severity.ERROR, x.code, x.on_date or date.min)):
        cat = _CATEGORY.get(i.code, "Scheduling rule")
        comp.append((_issue_group(i), cat, i.code, i.message, i.employee_id, name.get(i.employee_id, ""),
                     i.on_date or ""))
    for eid, mon, why in rot_exc:
        comp.append(("Soft / advisory", "Rotation", "ROTATION_EXCEPTION", f"Week of {mon:%d %b}: {why}", eid,
                     name.get(eid, ""), mon))
    for e in unassigned:
        comp.append(("Soft / advisory", "Unassigned employee", "UNASSIGNED",
                     f"{e.name} has no shift in the period.", e.employee_id, e.name, ""))
    for g in sorted(gaps, key=lambda x: (x.on_date, x.group)):
        comp.append(("Soft / advisory", "Staffing target", "SOFT_TARGET",
                     f"{g.group}: {g.shift} has {g.actual} of {g.target} planned.", "", "", g.on_date))
    gap_rows: list[tuple] = []
    for r in cov:
        if r.on_date.weekday() >= 5 or cov_na:
            continue
        for i in shifts_idx():
            need = r.target[i]
            if need is not None and r.counts[i] != need:
                gap_rows.append((r.team, r.location if r.location != "*" else "all", r.on_date, SHIFT_NAMES[i], need,
                                 r.counts[i], r.counts[i] - need,
                                 "Understaffed" if r.counts[i] < need else "Overstaffed"))
    t_gaps = Table("coverage_gaps", "Staffing differences by day",
                   ("Team", "Location", "Date", "Shift", "Required", "Assigned", "Difference", "Status"), tuple(gap_rows),
                   shift_cols=(3,)) if gap_rows else None
    t_comp = Table("compliance", "Findings",
                   ("Type", "Category", "Code", "Detail", "Employee ID", "Name", "Date"), tuple(comp),
                   "Hard rules must never be broken; soft items are preferences or approved exceptions.")
    counts: dict[tuple[str, str], int] = defaultdict(int)
    for row_ in comp:
        counts[(str(row_[0]), str(row_[1]))] += 1
    cat_rows = tuple((t, c, n) for (t, c), n in sorted(counts.items()))
    t_cat = Table("compliance_summary", "Findings by category", ("Type", "Category", "Count"), cat_rows)
    comp_tabs = ((t_cat, t_comp) if comp else ()) + ((t_gaps,) if t_gaps else ())
    sec_comp = Section("compliance", "Compliance and validation", comp_tabs,
                       f"{len(hard)} hard-rule violation(s), {len(comp) - len(hard)} soft / advisory item(s)")

    # ------------------------------------------------------------ G. comparison
    sections = [sec_shift, sec_loc, sec_emp, sec_week, sec_comp]
    t_cmp = _comparison(roster, prev) if prev is not None else None
    if prev is not None and t_cmp is not None:
        sections.append(Section("comparison", f"Comparison with {prev.info.first:%B %Y}", (t_cmp,)))
    return Report(info.year, info.month, flt, summary, tuple(sections), len(hard), len(comp) - len(hard), exceptions,
                  t_cmp is not None)


# --------------------------------------------------------------- comparison
def _month_metrics(r: Roster, memo: ReportMemo) -> dict:
    facts = {e.employee_id: memo.facts(r, e.employee_id) for e in r.employees}
    tot = [0, 0, 0]
    hours = leave = 0.0
    assigned = 0
    for f in facts.values():
        w = [sum(x.counts[i] for x in f.weeks.values()) for i in range(3)]
        for i in range(3):
            tot[i] += w[i]
        hours += sum(x.hours for x in f.weeks.values())
        leave += sum(x.leave for x in f.weeks.values())
        assigned += 1 if sum(w) else 0
    req, got = analytics.coverage_totals(analytics.coverage_rows(r))
    return {"employees": len(r.employees), "assigned": assigned, "shifts": tot, "hours": hours, "leave": leave,
            "cov": (100 * got / req) if req else None, "facts": facts}


def _comparison(cur: Roster, prev: Roster) -> Table | None:
    memo = ReportMemo()
    a, b = _month_metrics(prev, memo), _month_metrics(cur, memo)

    def diff(p, c):
        d = round(c - p, 2) if isinstance(c - p, float) else c - p
        return d

    rows: list[tuple] = []

    def add(label, p, c):
        rows.append((label, p, c, diff(p, c)))

    add("Employees", a["employees"], b["employees"])
    add("Assigned employees", a["assigned"], b["assigned"])
    for i, s in enumerate(SHIFT_NAMES):
        add(f"{s} shift-days", a["shifts"][i], b["shifts"][i])
    add("Night-shift (S3) days", a["shifts"][2], b["shifts"][2])
    add("Planned hours", round(a["hours"], 2), round(b["hours"], 2))
    add("Leave days", int(a["leave"]), int(b["leave"]))
    if a["cov"] is not None and b["cov"] is not None:
        rows.append(("Staffing coverage (%)", round(a["cov"], 1), round(b["cov"], 1), round(b["cov"] - a["cov"], 1)))
    # rotation continuity: last observed week of last month vs first observed week of this month
    cyc = rep = other = 0
    for eid, fb in b["facts"].items():
        fa = a["facts"].get(eid)
        if fa is None or not fa.observed or not fb.observed:
            continue
        lm, fm = max(fa.observed), min(fb.observed)
        if lm == fm:  # the boundary week belongs to both months: same shift is the same week, not a repeat
            cyc += 1
            continue
        s1, s2 = fa.observed[lm], fb.observed[fm]
        if s2 == s1:
            rep += 1
        elif s2 == {"S1": "S2", "S2": "S3", "S3": "S1"}[s1]:
            cyc += 1
        else:
            other += 1
    if cyc + rep + other:
        rows.append(("Rotation continuity – followed the cycle", None, cyc, None))
        rows.append(("Rotation continuity – repeated last shift", None, rep, None))
        rows.append(("Rotation continuity – other change", None, other, None))
    only_prev = len(set(a["facts"]) - set(b["facts"]))
    only_cur = len(set(b["facts"]) - set(a["facts"]))
    if only_prev or only_cur:
        rows.append(("Employees who left", None, only_prev, None))
        rows.append(("Employees who joined", None, only_cur, None))
    return Table("comparison", f"{cur.info.first:%B %Y} vs {prev.info.first:%B %Y}",
                 ("Measure", prev.info.first.strftime("%b %Y"), cur.info.first.strftime("%b %Y"), "Change"), tuple(rows),
                 shift_cols=())


def filter_options(roster: Roster) -> dict[str, list]:
    """Values for the report filters, all taken from the roster."""
    return {
        "locations": sorted({e.location for e in roster.employees if e.location}, key=str.casefold),
        "teams": sorted({e.team for e in roster.employees}, key=str.casefold),
        "shifts": list(SHIFT_NAMES),
        "weeks": [(w.monday, _week_label(w)) for w in roster.info.weeks],
    }


# ====================================================================== visual summary (the picture version)
@dataclass(frozen=True)
class Finding:
    level: str  # bad | warn | info | ok
    text: str


@dataclass(frozen=True)
class Delta:
    label: str
    previous: float
    current: float
    good_when: str = ""  # "up" | "down" | "" (neutral: a change is shown but not judged)


@dataclass(frozen=True)
class GridCell:
    status: str  # insights.GREEN / YELLOW / RED / BLUE / GREY
    text: str
    tip: str


@dataclass(frozen=True)
class Visual:
    """Chart-ready data for the report window. Derived from the same Report tables as the Excel report, so the two agree."""

    verdict: str  # ok | attention | bad
    headline: str
    tiles: tuple[tuple[str, str, str, str], ...]  # label, value, small text, tone
    weeks: tuple[tuple[str, tuple[int, int, int]], ...]
    partial_weeks: bool
    locations: tuple[tuple[str, tuple[int, int, int]], ...]
    team_hours: tuple[tuple[str, float], ...]
    leave_weeks: tuple[tuple[str, int], ...]
    nights: tuple[tuple[str, int], ...]
    grid_weeks: tuple[str, ...]
    grid_teams: tuple[str, ...]
    grid: dict[tuple[int, int], GridCell]
    deltas: tuple[Delta, ...]
    findings: tuple[Finding, ...]
    previous_label: str = ""


def _col(t: Table, header: str) -> int:
    return t.headers.index(header)


def _num(text: str, default: int = 0) -> int:
    try:
        return int(str(text).replace(",", "").split()[0])
    except (ValueError, IndexError):
        return default


def _short_week(label: str) -> str:
    head = label.split(" \u2013 ")[0].strip()
    return head + ("*" if "partial" in label else "")


def team_week_grid(roster: Roster, flt: ReportFilter) -> tuple[tuple[str, ...], tuple[str, ...], dict[tuple[int, int], GridCell]]:
    """Team x week coverage squares: the worst status of the team's shifts that week (same cells as the Overview heatmap)."""
    from . import insights  # local import: insights is a sibling service that itself builds on analytics

    cells = insights.heatmap(roster, "week", team=flt.team, location=flt.location, shift=flt.shift)
    if flt.week is not None:
        cells = [c for c in cells if c.when == flt.week]
    mondays = sorted({c.when for c in cells})
    wk = {w.monday: w for w in roster.info.weeks}
    teams = sorted({c.team for c in cells}, key=str.casefold)
    out: dict[tuple[int, int], GridCell] = {}
    order = (insights.RED, insights.YELLOW, insights.BLUE, insights.GREEN)
    for ti, team in enumerate(teams):
        for wi, mon in enumerate(mondays):
            cs = [c for c in cells if c.team == team and c.when == mon]
            if not cs:
                continue
            short = sum(max(0, c.required - c.assigned) for c in cs if c.required is not None)
            extra = sum(max(0, c.assigned - c.required) for c in cs if c.required is not None)
            status = next((st for st in order if any(c.status == st for c in cs)), insights.GREY)
            text = f"-{short}" if short else f"+{extra}" if extra else "OK" if status == insights.GREEN else "n/a"
            tip = (f"{team}, week of {mon:%d %b}: " + ("no coverage target to compare with" if status == insights.GREY else
                   f"{short} place(s) short and {extra} extra on the worst day of each shift" if (short or extra)
                   else "every shift has the planned number of people"))
            out[(ti, wi)] = GridCell(status, text, tip)
    labels = tuple(f"{wk[m].dates[0]:%d %b}" + ("*" if wk[m].is_partial else "") for m in mondays)
    return tuple(teams), labels, out


def build_visual(rep: Report, roster: Roster, flt: ReportFilter | None = None) -> Visual:
    """Turn the Report tables into the handful of numbers and series the report window draws."""
    flt = flt or rep.filter
    summ = dict(rep.summary)
    weekly = rep.table("weekly")
    shifts = rep.table("shift_summary")
    loc = rep.table("location_summary")
    emp = rep.table("employees")
    cmp_t = rep.table("comparison")

    weeks: tuple[tuple[str, tuple[int, int, int]], ...] = ()
    leave_weeks: tuple[tuple[str, int], ...] = ()
    if weekly:
        i1, i2, i3, il = (_col(weekly, h) for h in ("S1 employees", "S2 employees", "S3 employees", "Leave days"))
        weeks = tuple((_short_week(r[0]), (int(r[i1]), int(r[i2]), int(r[i3]))) for r in weekly.rows)
        lw = tuple((_short_week(r[0]), int(r[il])) for r in weekly.rows)
        leave_weeks = lw if any(v for _, v in lw) else ()
    locations: tuple[tuple[str, tuple[int, int, int]], ...] = ()
    if loc:
        a, b, c = (_col(loc, h) for h in ("S1 days", "S2 days", "S3 days"))
        locations = tuple((str(r[0]), (int(r[a]), int(r[b]), int(r[c]))) for r in loc.rows)
    team_hours: tuple[tuple[str, float], ...] = ()
    nights: tuple[tuple[str, int], ...] = ()
    if emp and emp.rows:
        it, ih, inn = _col(emp, "Team"), _col(emp, "Planned hours"), _col(emp, "Night-shift days")
        acc: dict[str, list[float]] = defaultdict(list)
        for r in emp.rows:
            acc[str(r[it])].append(float(r[ih]))
        team_hours = tuple((t, round(sum(v) / len(v), 1)) for t, v in sorted(acc.items(), key=lambda kv: kv[0].casefold()))
        vals = [int(r[inn]) for r in emp.rows]
        lo, hi = min(vals), max(vals)
        width = max(1, -(-(hi - lo + 1) // 8))  # at most 8 columns
        buckets: dict[int, int] = defaultdict(int)
        for v in vals:
            buckets[(v - lo) // width] += 1
        nights = tuple((f"{lo + k * width}" if width == 1 else f"{lo + k * width}-{min(hi, lo + (k + 1) * width - 1)}", n)
                       for k, n in sorted(buckets.items()))

    teams, grid_weeks, grid = team_week_grid(roster, flt)

    deltas: list[Delta] = []
    prev_label = ""
    if cmp_t:
        prev_label = cmp_t.headers[1]
        want = {"Employees": "", "Planned hours": "", "Night-shift (S3) days": "", "Leave days": "",
                "Staffing coverage (%)": "up"}
        for r in cmp_t.rows:
            if r[0] in want and r[1] is not None and r[2] is not None:
                deltas.append(Delta(str(r[0]), float(r[1]), float(r[2]), want[str(r[0])]))

    short_total = sum(int(r[_col(shifts, "Shortage")]) for r in shifts.rows) if shifts else 0
    hours_total = sum(float(r[_col(shifts, "Planned hours")]) for r in shifts.rows) if shifts else 0.0
    unassigned = _num(summ.get("Unassigned employees", "0"))
    cov_text = summ.get("Overall staffing coverage", "n/a")
    cov = cov_text.split(" (")[0] if cov_text[:1].isdigit() else "n/a"

    findings: list[Finding] = []
    if rep.hard_count:
        findings.append(Finding("bad", f"{rep.hard_count} rule violation(s). Fix them before you send this roster."))
    if unassigned:
        findings.append(Finding("warn", f"{unassigned} {'person has' if unassigned == 1 else 'people have'} no shift this month."))
    if short_total:
        findings.append(Finding("warn", f"Some shifts have fewer people than planned: {short_total} place(s) over the month. "
                                        "The grid shows where."))
    det = rep.table("compliance")
    if det:
        seen: dict[tuple[str, str], list[str]] = {}
        for r in det.rows:  # (Type, Category, Code, Detail, ...): one line per rule, with how many more are like it
            if r[1] == "Staffing target":
                continue
            seen.setdefault((str(r[0]), str(r[2])), []).append(str(r[3]))
        for (kind, _code), details in seen.items():
            more = f" (+{len(details) - 1} similar)" if len(details) > 1 else ""
            findings.append(Finding("bad" if kind == "Hard rule" else "info", details[0] + more))
    if roster.overrides:
        findings.append(Finding("info", f"{len(roster.overrides)} manual change(s) were made to the generated roster."))
    if leave_weeks:
        findings.append(Finding("info", f"{sum(v for _, v in leave_weeks)} leave day(s) are planned this month."))
    if cmp_t:
        by = {str(r[0]): r for r in cmp_t.rows}
        cyc = by.get("Rotation continuity \u2013 followed the cycle")
        rpt = by.get("Rotation continuity \u2013 repeated last shift")
        oth = by.get("Rotation continuity \u2013 other change")
        if cyc and rpt and oth:
            n = int(cyc[2]) + int(rpt[2]) + int(oth[2])
            findings.append(Finding("info", f"Rotation: {int(cyc[2])} of {n} people moved on to the next shift after last month."))
        j, left = by.get("Employees who joined"), by.get("Employees who left")
        if j or left:
            findings.append(Finding("info", f"Since last month: {int(j[2]) if j else 0} joined, {int(left[2]) if left else 0} left."))
    if not any(f.level in ("bad", "warn") for f in findings):
        findings.insert(0, Finding("ok", "Nothing needs attention."))

    bad = [f for f in findings if f.level == "bad"]
    warn = [f for f in findings if f.level == "warn"]
    if bad:
        verdict, headline = "bad", f"Not ready: {rep.hard_count} rule(s) are broken. Fix them before you send this roster."
    elif warn:
        verdict, headline = "attention", (
            "Ready to send, but 1 thing is worth a look." if len(warn) == 1
            else f"Ready to send, but {len(warn)} things are worth a look.")
    else:
        verdict, headline = "ok", "All clear: no rule is broken and everyone has a shift."
    tiles = (
        ("People", summ.get("Total employees", "0"), f"{summ.get('Teams', '0')} teams, {summ.get('Locations', '0')} locations",
         "teal"),
        ("Working days", summ.get("Working days", "0"), "weekdays this month", "indigo"),
        ("Planned hours", f"{hours_total:,.0f}", "all shifts, leave excluded", "teal"),
        ("Coverage", cov, "of planned shift places", "emerald" if not short_total else "amber"),
        ("Rule violations", str(rep.hard_count), "must be 0", "emerald" if not rep.hard_count else "coral"),
    )
    return Visual(verdict, headline, tiles, weeks, bool(weekly and any("partial" in str(r[0]) for r in weekly.rows)),
                  locations, team_hours, leave_weeks, nights, grid_weeks, teams, grid, tuple(deltas), tuple(findings),
                  prev_label)
