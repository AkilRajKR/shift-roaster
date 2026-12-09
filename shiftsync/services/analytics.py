"""Read-only analytics derived from the canonical roster (feeds dashboard, charts and Excel summaries)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from ..domain.employee import Employee, norm_key
from ..domain.policies import HistoryRecord, PoolBy
from ..domain.roster import Roster
from ..domain.shift import (
    LV,
    NA,
    WO,
    WORK_CODES,
    XO,
    Shift,
    get_tz,
    interval_for,
    nominal_hours,
    saturday_tail_hours,
    shift_of_code,
)
from ..scheduling.allocation import balanced_counts

Tri = tuple[int | None, int | None, int | None]


@dataclass(frozen=True)
class Totals:
    s1: int
    s2: int
    s3: int
    workdays: int
    wo: int
    other: int
    hours: float = 0.0  # planned clock hours for the month (shift length, counted on the day the shift starts)
    sat_tail: float = 0.0  # of which Saturday 00:00-00:30 carried over from Friday S2 shifts


def employee_totals(roster: Roster, employee_id: str) -> Totals:
    codes = roster.codes[employee_id]
    c = [0, 0, 0]
    wo = other = 0
    hours = tail = 0.0
    alt_end = roster.policy.friday_alt_end
    for d, code in zip(roster.dates, codes, strict=True):
        sh = shift_of_code(code)
        if sh is not None:
            c[sh.idx] += 1
            hours += nominal_hours(code, alt_end)
            tail += saturday_tail_hours(d, code)
        elif code == WO:
            wo += 1
        elif code in (LV, NA, XO):
            other += 1
    return Totals(c[0], c[1], c[2], sum(c), wo, other, round(hours, 4), round(tail, 4))


@dataclass(frozen=True)
class CoverageRow:
    group: str
    team: str
    location: str
    on_date: date
    monday: date
    counts: tuple[int, int, int]
    target: Tri
    minimum: Tri
    maximum: Tri
    available: int
    working: int
    off: int

    def shortage(self, i: int) -> int:
        t = self.target[i]
        return max(0, t - self.counts[i]) if t is not None else 0

    def hard_violation(self, i: int) -> bool:
        lo, hi = self.minimum[i], self.maximum[i]
        return (lo is not None and self.counts[i] < lo) or (hi is not None and self.counts[i] > hi)


def coverage_rows(roster: Roster) -> list[CoverageRow]:
    pooled = roster.policy.pool_by == PoolBy.TEAM
    buckets: dict[tuple[str, ...], list[Employee]] = defaultdict(list)
    for e in roster.employees:
        buckets[(norm_key(e.team),) if pooled else (norm_key(e.team), norm_key(e.location))].append(e)
    first = roster.info.first
    rows: list[CoverageRow] = []
    for key, members in buckets.items():
        label = members[0].team if pooled else f"{members[0].team} / {members[0].location}"
        loc = "*" if pooled else members[0].location
        loc_key = None if pooled else key[1]
        for d in roster.dates:
            monday = d - timedelta(days=d.weekday())
            counts = [0, 0, 0]
            avail = working = off = 0
            for e in members:
                c = roster.codes[e.employee_id][(d - first).days]
                sh = shift_of_code(c)
                if sh is not None:
                    counts[sh.idx] += 1
                    working += 1
                if c not in (WO, LV, NA):
                    avail += 1
                if c in (WO, LV, NA, XO):
                    off += 1
            if d.weekday() >= 5:
                target: Tri = (None, None, None)
                spec_min: Tri = (None, None, None)
                spec_max: Tri = (None, None, None)
            else:
                spec = roster.coverage.spec_for(key[0], loc_key, d, monday, norm_key)
                target = spec.target if spec.explicit else balanced_counts(avail)
                spec_min, spec_max = spec.minimum, spec.maximum
            rows.append(CoverageRow(label, members[0].team, loc, d, monday, (counts[0], counts[1], counts[2]),
                                    target, spec_min, spec_max, avail, working, off))
    rows.sort(key=lambda r: (r.team.casefold(), r.location.casefold(), r.on_date))
    return rows


def coverage_totals(rows: list[CoverageRow]) -> tuple[int, int]:
    """(required, covered) shift places over the weekday rows that have a target; covered never exceeds the target."""
    req = got = 0
    for r in rows:
        if r.on_date.weekday() >= 5:
            continue
        for i in range(3):
            t = r.target[i]
            if t is not None:
                req += t
                got += min(t, r.counts[i])
    return req, got


def observed_week_shifts(roster: Roster, employee_id: str) -> dict[date, Shift]:
    """Weekly shift per Monday as visible in the cells (the canonical truth for charts/export)."""
    out: dict[date, Shift] = {}
    first = roster.info.first
    for d, code in zip(roster.dates, roster.codes[employee_id], strict=True):
        sh = shift_of_code(code)
        if sh is None and code == XO:
            sh = Shift.S2
        if sh is not None:
            out.setdefault(d - timedelta(days=d.weekday()), sh)
    _ = first
    return out


def team_names(roster: Roster) -> list[str]:
    return sorted({e.team for e in roster.employees}, key=str.casefold)


def team_shift_table(roster: Roster, team: str | None = None) -> tuple[list[date], list[dict]]:
    """Per-employee weekly shift for one team (or all teams when team is None). Read from the cells."""
    mondays = [w.monday for w in roster.info.weeks]
    rows: list[dict] = []
    for e in roster.employees:
        if team is not None and e.team != team:
            continue
        obs = observed_week_shifts(roster, e.employee_id)
        t = employee_totals(roster, e.employee_id)
        rows.append({"id": e.employee_id, "name": e.name, "team": e.team, "location": e.location, "phone": e.phone,
                     "weeks": [obs.get(m) for m in mondays], "s1": t.s1, "s2": t.s2, "s3": t.s3,
                     "days": t.workdays, "hours": t.hours})
    return mondays, rows


def weekly_distribution(roster: Roster, team: str | None = None) -> list[tuple[date, tuple[int, int, int]]]:
    acc: dict[date, list[int]] = {w.monday: [0, 0, 0] for w in roster.info.weeks}
    for e in roster.employees:
        if team is not None and e.team != team:
            continue
        for m, sh in observed_week_shifts(roster, e.employee_id).items():
            acc[m][sh.idx] += 1
    return [(m, (v[0], v[1], v[2])) for m, v in sorted(acc.items())]


def team_distribution(roster: Roster) -> list[tuple[str, tuple[int, int, int]]]:
    """Total assigned working days by team/location and shift."""
    acc: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for e in roster.employees:
        t = employee_totals(roster, e.employee_id)
        a = acc[f"{e.team} / {e.location}"]
        a[0] += t.s1
        a[1] += t.s2
        a[2] += t.s3
    return [(k, (v[0], v[1], v[2])) for k, v in sorted(acc.items())]


def staffing_gap_summary(rows: list[CoverageRow]) -> list[tuple[str, int]]:
    acc: dict[str, int] = defaultdict(int)
    for r in rows:
        if r.on_date.weekday() < 5:
            acc[r.group] += sum(r.shortage(i) for i in range(3))
    return sorted(acc.items())


def rotation_balance(roster: Roster) -> dict[str, tuple[int, int, int]]:
    """Weeks worked on S1/S2/S3 per employee in this month (for the rotation balance chart)."""
    out = {}
    for e in roster.employees:
        c = [0, 0, 0]
        for sh in observed_week_shifts(roster, e.employee_id).values():
            c[sh.idx] += 1
        out[e.employee_id] = (c[0], c[1], c[2])
    return out


def kpis(roster: Roster) -> dict[str, object]:
    cov = coverage_rows(roster)
    weekday_rows = [r for r in cov if r.on_date.weekday() < 5]
    target_units = sum(t for r in weekday_rows for t in r.target if t is not None)
    covered = sum(min(r.counts[i], t) for r in weekday_rows for i, t in enumerate(r.target) if t is not None)
    planned = sum(employee_totals(roster, e.employee_id).workdays for e in roster.employees)
    exc = 0
    for e in roster.employees:
        seq = sorted(observed_week_shifts(roster, e.employee_id).items())
        exc += sum(1 for (_, a), (_, b) in zip(seq, seq[1:], strict=False) if b != a.next())
    return {
        "employees": len(roster.employees),
        "teams": len({norm_key(e.team) for e in roster.employees}),
        "locations": len({norm_key(e.location) for e in roster.employees}),
        "calendar_days": roster.info.days,
        "working_days": roster.info.workdays,
        "weekend_days": roster.info.weekend_days,
        "planned_assignments": planned,
        "coverage_pct": (100.0 * covered / target_units) if target_units else None,
        "shortage_units": target_units - covered,
        "non_cyclic_transitions": exc,
        "weeks": len(roster.info.weeks),
    }


# ----------------------------------------------------------- carry-forward
def next_history(roster: Roster) -> list[HistoryRecord]:
    """Rotation-history rows to export so the next month continues seamlessly (partial weeks counted once)."""
    tz = get_tz(roster.policy.timezone)
    out: list[HistoryRecord] = []
    anchor = roster.solver.anchor_date
    for e in roster.employees:
        prev = roster.history.get(e.employee_id)
        obs = sorted(observed_week_shifts(roster, e.employee_id).items())
        if not obs:
            if prev is not None:
                out.append(prev)
            continue
        counts = list(prev.counts) if prev else [0, 0, 0]
        for monday, sh in obs:
            if prev is None or monday > prev.week_start:
                counts[sh.idx] += 1
        last_monday, last_shift = obs[-1]
        last_end: datetime | None = None
        for d, code in zip(roster.dates, roster.codes[e.employee_id], strict=True):
            if code in WORK_CODES:
                iv = interval_for(d, code, tz, roster.policy.friday_alt_end)
                if iv and (last_end is None or iv[1] > last_end):
                    last_end = iv[1]
        phase = roster.phases.get(e.employee_id)
        out.append(HistoryRecord(e.employee_id, last_monday, last_shift, phase, (counts[0], counts[1], counts[2]),
                                 last_end, anchor, "generated"))
    return out
