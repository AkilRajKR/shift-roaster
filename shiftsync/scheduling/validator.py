"""Strict independent roster validator.

It deliberately re-derives everything from the final roster cells (status codes) and the input facts. It shares no
code with the solver or the round-robin engine, so a bug in either cannot hide itself.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from ..domain.employee import Employee, norm_key
from ..domain.policies import FridayMode, PoolBy, RotationMode, WeekendPolicy
from ..domain.roster import Roster
from ..domain.shift import (
    ALL_CODES,
    LV,
    NA,
    S2A,
    WO,
    WORK_CODES,
    XO,
    Shift,
    elapsed_hours,
    get_tz,
    interval_for,
    shift_of_code,
)
from .allocation import balanced_counts
from .diagnostics import Issue, Severity, SoftGap

SHIFT_LIST = (Shift.S1, Shift.S2, Shift.S3)


@dataclass
class ValidationReport:
    issues: list[Issue] = field(default_factory=list)
    soft_gaps: list[SoftGap] = field(default_factory=list)
    carryovers: list[tuple[str, date]] = field(default_factory=list)  # Friday S2 ending after midnight Saturday
    weekend_touching_intervals: int = 0
    rotation_exceptions: list[tuple[str, date, str]] = field(default_factory=list)
    checks_run: int = 0

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == Severity.ERROR]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == Severity.WARNING]

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def total_soft_gap_units(self) -> int:
        return sum(g.gap for g in self.soft_gaps if g.gap > 0)

    def summary(self) -> str:
        return (f"{len(self.errors)} hard error(s), {len(self.warnings)} warning(s), "
                f"{len(self.soft_gaps)} soft target gap row(s)")


def _err(rep: ValidationReport, code: str, msg: str, emp: str = "", d: date | None = None, group: str = "") -> None:
    rep.issues.append(Issue(Severity.ERROR, code, msg, emp, d, group))


def _warn(rep: ValidationReport, code: str, msg: str, emp: str = "", d: date | None = None, group: str = "") -> None:
    rep.issues.append(Issue(Severity.WARNING, code, msg, emp, d, group))


def validate_roster(roster: Roster) -> ValidationReport:
    rep = ValidationReport()
    policy = roster.policy
    dates = roster.dates
    tz = get_tz(policy.timezone)

    _check_calendar(rep, roster)
    ids = [e.employee_id for e in roster.employees]
    if len(ids) != len(set(ids)):
        _err(rep, "DUP_EMPLOYEE", "Duplicate employee IDs in roster.")
    if set(roster.codes) != set(ids):
        _err(rep, "EMPLOYEE_SET", "Roster rows do not match the employee list (missing or extra employees).")
    if policy.weekend_policy is None:
        _err(rep, "NO_WEEKEND_POLICY", "No weekend policy selected.")
        return rep

    by_week: dict[date, list[date]] = defaultdict(list)
    for d in dates:
        by_week[d - timedelta(days=d.weekday())].append(d)
    weekend_total = sum(1 for d in dates if d.weekday() >= 5)

    for e in roster.employees:
        codes = roster.codes.get(e.employee_id)
        if codes is None:
            continue
        rep.checks_run += 1
        if len(codes) != len(dates):
            _err(rep, "ROW_LENGTH", f"{len(codes)} cells for {len(dates)} dates.", e.employee_id)
            continue
        _check_cells(rep, roster, e, codes, by_week)
        obs = _check_weeks(rep, roster, e, codes, by_week)
        _check_intervals(rep, roster, e, codes, by_week, tz)
        _check_rotation(rep, roster, e, obs)
        wo = sum(1 for c in codes if c == WO)
        work = sum(1 for c in codes if c in WORK_CODES)
        other = sum(1 for c in codes if c in (LV, NA, XO))
        if wo + work + other != len(dates):
            _err(rep, "TOTALS", f"Totals do not reconcile ({work}+{wo}+{other} != {len(dates)}).", e.employee_id)
        if wo != weekend_total:
            _err(rep, "WO_TOTAL", f"{wo} WO cells but {weekend_total} weekend dates.", e.employee_id)
    _check_coverage(rep, roster)
    if rep.carryovers:
        _warn(rep, "FRIDAY_S2_CARRYOVER",
              f"{len(rep.carryovers)} Friday S2 shift(s) end at 00:30 on Saturday (roster-date weekend policy, "
              "acknowledged). Saturday is not fully work-free for these employees.")
    return rep


# ---------------------------------------------------------------- calendar
def _check_calendar(rep: ValidationReport, roster: Roster) -> None:
    from calendar import monthrange

    y, m = roster.info.year, roster.info.month
    n = monthrange(y, m)[1]
    expected = tuple(date(y, m, d) for d in range(1, n + 1))
    if roster.dates != expected:
        _err(rep, "CALENDAR", f"Roster dates are not exactly 01..{n:02d} of {y}-{m:02d}.")
    rep.checks_run += 1


# ------------------------------------------------------------------- cells
def _check_cells(rep: ValidationReport, roster: Roster, e: Employee, codes: tuple[str, ...],
                 by_week: dict[date, list[date]]) -> None:
    pol = roster.policy
    strict = pol.weekend_policy == WeekendPolicy.STRICT_CALENDAR
    eligible = e.eligible_shifts
    for d, c in zip(roster.dates, codes, strict=True):
        if c not in ALL_CODES:
            _err(rep, "BAD_CODE", f"Unknown status '{c}'.", e.employee_id, d)
            continue
        if d.weekday() >= 5:
            if c != WO:
                _err(rep, "WEEKEND_NOT_WO", f"{d:%a %d} must be WO, found {c}.", e.employee_id, d)
            continue
        if c == WO:
            _err(rep, "WEEKDAY_WO", f"Unauthorised weekday WO on {d:%a %d}.", e.employee_id, d)
        elif not e.employed_on(d):
            if c != NA:
                _err(rep, "NOT_EMPLOYED", f"Assigned {c} while not employed/inactive.", e.employee_id, d)
        elif d in e.leave_dates:
            if c != LV:
                _err(rep, "LEAVE_IGNORED", f"Assigned {c} on approved leave.", e.employee_id, d)
        elif c in (LV, NA):
            _err(rep, "UNEXPLAINED_OFF", f"{c} on {d:%a %d} without leave/employment reason.", e.employee_id, d)
        elif c in WORK_CODES:
            sh = shift_of_code(c)
            if sh not in eligible:
                _err(rep, "NOT_ELIGIBLE", f"{c} not permitted for this employee (allowed: "
                     f"{', '.join(sorted(s.value for s in eligible))}).", e.employee_id, d)
            if c == S2A and not (strict and pol.friday_mode == FridayMode.ALTERNATE and d.weekday() == 4):
                _err(rep, "S2A_NOT_APPROVED", "S2A used without an approved Friday alternate rule.", e.employee_id, d)
            if c == "S2" and d.weekday() == 4 and strict and pol.friday_mode != FridayMode.NONE:
                _err(rep, "FRIDAY_S2_UNMAPPED", "Plain Friday S2 under a Friday exception rule.", e.employee_id, d)
        elif c == XO and not (strict and pol.friday_mode == FridayMode.EXEMPT and d.weekday() == 4):
            _err(rep, "XO_NOT_APPROVED", "XO used without an approved Friday exemption.", e.employee_id, d)


def _check_weeks(rep: ValidationReport, roster: Roster, e: Employee, codes: tuple[str, ...],
                 by_week: dict[date, list[date]]) -> dict[date, Shift]:
    """Each Monday-Sunday week must use ONE shift on all of its eligible weekdays. Returns observed weekly shifts."""
    first = roster.info.first
    obs: dict[date, Shift] = {}
    for monday, ds in sorted(by_week.items()):
        shifts = set()
        xo = False
        for d in ds:
            c = codes[(d - first).days]
            sh = shift_of_code(c)
            if sh is not None:
                shifts.add(sh)
            elif c == XO:
                xo = True
        if xo:
            shifts.add(Shift.S2)
        if len(shifts) > 1:
            _err(rep, "WEEK_MIXED", f"Week of {monday:%d %b}: mixed shifts "
                 f"{', '.join(sorted(s.value for s in shifts))}.", e.employee_id, monday)
        if shifts:
            obs[monday] = sorted(shifts, key=lambda s: s.idx)[0]
    return obs


# --------------------------------------------------------------- intervals
def _check_intervals(rep: ValidationReport, roster: Roster, e: Employee, codes: tuple[str, ...],
                     by_week: dict[date, list[date]], tz) -> None:
    pol = roster.policy
    strict = pol.weekend_policy == WeekendPolicy.STRICT_CALENDAR
    ivs: list[tuple[date, str, datetime, datetime]] = []
    for d, c in zip(roster.dates, codes, strict=True):
        if c in WORK_CODES:
            iv = interval_for(d, c, tz, pol.friday_alt_end)
            if iv:
                ivs.append((d, c, iv[0], iv[1]))
    # weekend intersection (interval level, reported separately from roster-date WO)
    for d, c, s, en in ivs:
        sat = d + timedelta(days=(5 - d.weekday()) % 7 if d.weekday() < 5 else 0)
        if d.weekday() >= 5:
            continue
        w_start = datetime.combine(sat, time.min, tzinfo=tz)
        w_end = w_start + timedelta(days=2)
        w_end = datetime.combine(sat + timedelta(days=2), time.min, tzinfo=tz)
        if s < w_end and en > w_start:
            rep.weekend_touching_intervals += 1
            if strict:
                _err(rep, "WEEKEND_INTERVAL", f"{c} on {d:%a %d %b} runs into the physical weekend "
                     f"(ends {en:%a %d %H:%M}).", e.employee_id, d)
            else:
                rep.carryovers.append((e.employee_id, d))
    prev_end = None
    hist = roster.history.get(e.employee_id)
    if hist and hist.last_end and ivs:
        prev_end = hist.last_end
    prev_d = None
    for d, c, s, en in ivs:
        if prev_end is not None:
            if s < prev_end:
                _err(rep, "OVERLAP", f"{c} on {d:%d %b} overlaps the previous shift (ends {prev_end:%d %b %H:%M}).",
                     e.employee_id, d)
            elif pol.min_rest_hours is not None:
                rest = elapsed_hours(prev_end, s)
                if rest + 1e-9 < pol.min_rest_hours:
                    _err(rep, "MIN_REST", f"Only {rest:.2f}h rest before {c} on {d:%a %d %b} "
                         f"(minimum {pol.min_rest_hours:g}h).", e.employee_id, d)
        prev_end = en
        prev_d = d
    _ = prev_d
    if pol.max_weekly_hours is not None:
        for monday, ds in by_week.items():
            hours = sum(elapsed_hours(s, en) for d, _c, s, en in ivs if d in set(ds))
            if hours > pol.max_weekly_hours + 1e-9:
                _err(rep, "MAX_WEEKLY_HOURS", f"Week of {monday:%d %b}: {hours:.2f}h exceeds "
                     f"{pol.max_weekly_hours:g}h.", e.employee_id, monday)


# ---------------------------------------------------------------- rotation
def _check_rotation(rep: ValidationReport, roster: Roster, e: Employee, obs: dict[date, Shift]) -> None:
    pol = roster.policy
    seq = sorted(obs.items())
    hist = roster.history.get(e.employee_id)
    approved = roster.approved_exceptions
    if hist is not None and seq:
        first_monday = seq[0][0]
        if hist.week_start == first_monday:
            if seq[0][1] != hist.shift and (e.employee_id, first_monday) not in approved:
                _err(rep, "HISTORY_LOCK", f"Week of {first_monday:%d %b} continues a week already rostered as "
                     f"{hist.shift.value}; found {seq[0][1].value}.", e.employee_id, first_monday)
        elif hist.week_start + timedelta(days=7) == first_monday:
            seq.insert(0, (hist.week_start, hist.shift))
    exempt_all = len(e.eligible_shifts) <= 1 or e.employee_id in pol.repeat_exceptions
    for (m1, s1), (m2, s2) in zip(seq, seq[1:], strict=False):
        excused = (e.employee_id, m1) in approved or (e.employee_id, m2) in approved
        if len(e.eligible_shifts) <= 1:
            continue
        if pol.rotation_mode == RotationMode.STRICT_CYCLE:
            if s2 != s1.next():
                if excused:
                    rep.rotation_exceptions.append((e.employee_id, m2, "approved manual override"))
                else:
                    _err(rep, "ROTATION_STRICT", f"Week {m2:%d %b}: {s2.value} follows {s1.value}; "
                         f"strict cycle requires {s1.next().value}.", e.employee_id, m2)
        else:
            if s2 == s1:
                if exempt_all or excused:
                    rep.rotation_exceptions.append((e.employee_id, m2, "approved repeat of " + s1.value))
                else:
                    _err(rep, "ROTATION_REPEAT", f"Week {m2:%d %b}: {s1.value} repeated in consecutive working weeks.",
                         e.employee_id, m2)
            elif s2 != s1.next():
                rep.rotation_exceptions.append((e.employee_id, m2, f"non-cyclic move {s1.value}->{s2.value}"))


# ---------------------------------------------------------------- coverage
def _check_coverage(rep: ValidationReport, roster: Roster) -> None:
    pol = roster.policy
    pooled = pol.pool_by == PoolBy.TEAM
    buckets: dict[tuple[str, ...], list[Employee]] = defaultdict(list)
    for e in roster.employees:
        buckets[(norm_key(e.team),) if pooled else (norm_key(e.team), norm_key(e.location))].append(e)
    for key, members in buckets.items():
        team_key = key[0]
        loc_key = None if pooled else key[1]
        label = members[0].team if pooled else f"{members[0].team} / {members[0].location}"
        for d in roster.dates:
            if d.weekday() >= 5:
                continue
            monday = d - timedelta(days=d.weekday())
            counts = [0, 0, 0]
            avail = 0
            for e in members:
                row = roster.codes.get(e.employee_id)
                if row is None or len(row) != len(roster.dates):
                    continue  # reported separately as a missing/short row
                c = row[(d - roster.info.first).days]
                sh = shift_of_code(c)
                if sh is not None:
                    counts[sh.idx] += 1
                if c not in (WO, LV, NA):
                    avail += 1
            spec = roster.coverage.spec_for(team_key, loc_key, d, monday, norm_key)
            if spec.explicit:
                targets = spec.target
            else:
                targets = balanced_counts(avail)
            for s in SHIFT_LIST:
                i = s.idx
                lo, hi = spec.minimum[i], spec.maximum[i]
                if lo is not None and counts[i] < lo:
                    _err(rep, "COVERAGE_MIN", f"{s.value} has {counts[i]} < hard minimum {lo}.", "", d, label)
                if hi is not None and counts[i] > hi:
                    _err(rep, "COVERAGE_MAX", f"{s.value} has {counts[i]} > hard maximum {hi}.", "", d, label)
                t = targets[i]
                if t is not None and counts[i] < t:
                    rep.soft_gaps.append(SoftGap(label, d, s.value, t, counts[i]))
