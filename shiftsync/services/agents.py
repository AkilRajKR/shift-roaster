"""Task agents: rule-based helpers that do work a person would otherwise do by hand (3.3).

They are plain, deterministic code: no AI model, no network, no data leaves the computer. Every agent only uses the
scheduling, validation and analytics code that already exists, so an agent can never create a roster the validator would refuse.

* Leave Desk      reads pasted leave requests ("Ravi S 8-9 Dec, EMP003 15 Dec"), finds the people and dates, previews the
                  coverage impact and applies everything as one undoable step.
* Pre-flight      reads the roster, the validation report and the fairness figures and says, in plain words, whether it can be
                  exported and what still needs a person.
* Month Autopilot (orchestrated by the main window, helpers here) next month -> generate -> check -> save -> export.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ..domain.employee import Employee
from ..domain.shift import LV
from . import analytics, insights

MONTH_NAMES = {m: i for i, names in enumerate(
    ("jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july", "aug august",
     "sep sept september", "oct october", "nov november", "dec december"), start=1) for m in names.split()}
_MON = "|".join(sorted(MONTH_NAMES, key=len, reverse=True))
_SEP = r"(?:-|–|—|to|till|until|through)"
_ORD = r"(?:st|nd|rd|th)?"
_STOP = frozenset("""a an and are as at be but by cancel cancelled canceled day days for from has have holiday i in is it leave leaves
needs need of off on or please plus remove removed revoke taken take that the their then to till until vacation with will
absent also add apply approved week weeks this next monthly month dates date""".split())


# ====================================================================== Leave Desk
@dataclass(frozen=True)
class LeaveRequest:
    line_no: int
    text: str
    employees: tuple[tuple[str, str], ...]  # (employee_id, name)
    dates: tuple[date, ...]
    mode: str  # add | remove
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class LeaveIssue:
    line_no: int
    text: str
    problem: str
    suggestion: str


@dataclass
class LeaveParse:
    year: int
    month: int
    requests: list[LeaveRequest] = field(default_factory=list)
    issues: list[LeaveIssue] = field(default_factory=list)

    @property
    def people(self) -> int:
        return len({e[0] for r in self.requests for e in r.employees})

    @property
    def day_count(self) -> int:
        return sum(len(r.dates) * len(r.employees) for r in self.requests)


class _Directory:
    """Fast lookup of people by ID, full name or name word (built once per parse; 10,000 people stay instant)."""

    def __init__(self, employees: list[Employee] | tuple[Employee, ...]) -> None:
        self.by_id = {e.employee_id.casefold(): e for e in employees}
        self.by_name: dict[str, list[Employee]] = {}
        self.by_word: dict[str, list[Employee]] = {}
        for e in employees:
            self.by_name.setdefault(" ".join(e.name.casefold().split()), []).append(e)
            for w in set(re.findall(r"[a-z0-9]{3,}", e.name.casefold())):
                self.by_word.setdefault(w, []).append(e)
        # longest first, so "Ravi Shankar" wins over "Ravi"
        self.keys = sorted([*self.by_id, *self.by_name], key=len, reverse=True)
        self.pattern = re.compile(r"(?<![\w])(" + "|".join(re.escape(k) for k in self.keys) + r")(?![\w])",
                                  re.IGNORECASE) if self.keys else None

    def find(self, text: str) -> list[tuple[int, int, list[Employee], str]]:
        """(start, end, candidates, how) for every person mentioned, in text order."""
        found: list[tuple[int, int, list[Employee], str]] = []
        if self.pattern is None:
            return found
        for m in self.pattern.finditer(text):
            k = m.group(1).casefold()
            if k in self.by_id:
                found.append((m.start(), m.end(), [self.by_id[k]], "id"))
            else:
                found.append((m.start(), m.end(), list(self.by_name[" ".join(k.split())]), "name"))
        return found


def _year_for(month: int, year: int, plan_month: int) -> int:
    if month < plan_month - 6:
        return year + 1
    if month > plan_month + 6:
        return year - 1
    return year


def _safe_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _span(a: date, b: date) -> list[date]:
    if b < a:
        a, b = b, a
    return [a + timedelta(days=i) for i in range((b - a).days + 1)]


def _find_dates(text: str, year: int, month: int) -> tuple[list[tuple[int, int, list[date]]], list[str]]:
    """Date expressions in ``text`` as (start, end, dates); unreadable ones come back as problems, never skipped silently."""
    found: list[tuple[int, int, list[date]]] = []
    bad: list[str] = []
    work = text

    def take(m: re.Match, dates: list[date | None], raw: str | None = None) -> str:
        ok = [d for d in dates if d is not None]
        if len(ok) != len(dates):
            bad.append(raw or m.group(0).strip())
        else:
            found.append((m.start(), m.end(), _span(ok[0], ok[-1]) if len(ok) == 2 else ok))
        return " " * (m.end() - m.start())

    def sub(pat: str, fn) -> None:
        nonlocal work
        out, last = [], 0
        for m in re.finditer(pat, work, re.IGNORECASE):
            out.append(work[last:m.start()])
            out.append(fn(m))
            last = m.end()
        out.append(work[last:])
        work = "".join(out)

    def mon_year(mon: str) -> tuple[int, int]:
        mm = MONTH_NAMES[mon.lower()]
        return mm, _year_for(mm, year, month)

    sub(r"(?<![\w/-])(\d{4})-(\d{1,2})-(\d{1,2})(?![\w/-])",
        lambda m: take(m, [_safe_date(int(m[1]), int(m[2]), int(m[3]))]))
    sub(r"(?<![\w/.-])(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?![\w/.-])",
        lambda m: take(m, [_safe_date(int(m[3]) + (2000 if int(m[3]) < 100 else 0), int(m[2]), int(m[1]))]))
    # 28 Nov to 2 Dec
    sub(rf"(\d{{1,2}}){_ORD}\s+({_MON})\.?\s*{_SEP}\s*(\d{{1,2}}){_ORD}\s+({_MON})\b",
        lambda m: take(m, [_safe_date(mon_year(m[2])[1], mon_year(m[2])[0], int(m[1])),
                           _safe_date(mon_year(m[4])[1], mon_year(m[4])[0], int(m[3]))]))
    # 8-12 Dec
    sub(rf"(?<![\w/])(\d{{1,2}}){_ORD}\s*{_SEP}\s*(\d{{1,2}}){_ORD}\s+({_MON})\b",
        lambda m: take(m, [_safe_date(mon_year(m[3])[1], mon_year(m[3])[0], int(m[1])),
                           _safe_date(mon_year(m[3])[1], mon_year(m[3])[0], int(m[2]))]))
    # Dec 8-12
    sub(rf"\b({_MON})\.?\s+(\d{{1,2}}){_ORD}\s*{_SEP}\s*(\d{{1,2}}){_ORD}(?![\w/])",
        lambda m: take(m, [_safe_date(mon_year(m[1])[1], mon_year(m[1])[0], int(m[2])),
                           _safe_date(mon_year(m[1])[1], mon_year(m[1])[0], int(m[3]))]))
    # 8 Dec
    sub(rf"(?<![\w/])(\d{{1,2}}){_ORD}\s+({_MON})\b",
        lambda m: take(m, [_safe_date(mon_year(m[2])[1], mon_year(m[2])[0], int(m[1]))]))
    # Dec 8
    sub(rf"\b({_MON})\.?\s+(\d{{1,2}}){_ORD}(?![\w/])",
        lambda m: take(m, [_safe_date(mon_year(m[1])[1], mon_year(m[1])[0], int(m[2]))]))
    # bare 8-12 / 8 : the month being planned
    sub(rf"(?<![\w/.:-])(\d{{1,2}}){_ORD}\s*{_SEP}\s*(\d{{1,2}}){_ORD}(?![\w/.:-])",
        lambda m: take(m, [_safe_date(year, month, int(m[1])), _safe_date(year, month, int(m[2]))]))
    sub(rf"(?<![\w/.:-])(\d{{1,2}}){_ORD}(?![\w/.:])",
        lambda m: take(m, [_safe_date(year, month, int(m[1]))]))
    found.sort(key=lambda x: x[0])
    return found, bad


_GLUE = re.compile(r"^[\s,;&:+/()\-]*(?:and)?[\s,;&:+/()\-]*$", re.IGNORECASE)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip(" ,;:-")


def parse_leave_requests(text: str, employees, year: int, month: int) -> LeaveParse:
    """Turn free text into leave requests for the roster month. One request per line; people and dates can come in either
    order. Everything that cannot be understood is reported as an issue with a suggestion, nothing is dropped silently.

    Examples: ``Ravi S 8-9 Dec``, ``EMP003, EMP004 15 Dec to 17 Dec``, ``8-9 Dec: Priya P and Ravi S``,
    ``cancel leave Ravi S 9 Dec``, ``Ravi S 8 Dec, Priya P 15 Dec``."""
    out = LeaveParse(year, month)
    directory = _Directory(list(employees))
    first = date(year, month, 1)
    last = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
    for no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        mode = "remove" if re.match(r"^\s*(cancel|remove|revoke|undo|delete|clear)\b", line, re.IGNORECASE) else "add"
        mentions = directory.find(line)
        masked = list(line)
        for s, e, _c, _h in mentions:
            masked[s:e] = " " * (e - s)
        rest = "".join(masked)
        # first-name / surname words that identify exactly one person
        words: list[tuple[int, int, list[Employee], str]] = []
        for m in re.finditer(r"[A-Za-z][A-Za-z0-9]{2,}", rest):
            w = m.group(0).casefold()
            if w in _STOP or w in MONTH_NAMES or w not in directory.by_word:
                continue
            words.append((m.start(), m.end(), directory.by_word[w], "word"))
            masked[m.start():m.end()] = " " * (m.end() - m.start())
        mentions = sorted(mentions + words, key=lambda x: x[0])
        masked_s = "".join(masked)
        dates, bad = _find_dates(masked_s, year, month)
        problems: list[str] = []
        for b in bad:
            problems.append(f"'{b}' is not a real date")
        if not mentions:
            out.issues.append(LeaveIssue(no, line, "No employee recognised on this line.",
                                         "Use the employee ID (EMP001) or the name exactly as it appears in the roster."))
            continue
        if not dates:
            out.issues.append(LeaveIssue(no, line, "; ".join(problems) or "No date found on this line.",
                                         "Write dates like 8-9 Dec, 15 Dec to 17 Dec, 2026-12-08 or just 8-9."))
            continue
        # people and date groups in text order; consecutive date expressions form one group
        groups: list[tuple[int, int, list[date]]] = []
        for s, e, ds in dates:
            if groups and _GLUE.match(line[groups[-1][1]:s]):
                groups[-1] = (groups[-1][0], e, groups[-1][2] + ds)
            else:
                groups.append((s, e, list(ds)))
        events: list[tuple[int, str, Any]] = sorted(
            [(m[0], "P", m) for m in mentions] + [(g[0], "D", g) for g in groups], key=lambda x: x[0])
        assign: list[tuple[list, list[date]]] = []
        buf: list = []
        lead: list[date] = []
        for _pos, kind, item in events:
            if kind == "P":
                buf.append(item)
            elif buf:
                assign.append((buf, item[2]))
                buf = []
            else:
                lead += item[2]
        if buf:
            assign.append((buf, []))
        if lead:  # dates written first apply to everyone named on the line
            assign = [(p, ds + lead) for p, ds in assign] or assign
        for people, ds in assign:
            if not ds:
                ds = [d for _p, dd in assign for d in dd]  # trailing person: share the line's dates
            ids: list[tuple[str, str]] = []
            notes: list[str] = list(problems)
            for _s, _e, cands, how in people:
                if len(cands) > 1:
                    out.issues.append(LeaveIssue(no, line, "More than one person matches '" + line[_s:_e] + "': "
                                                 + ", ".join(f"{c.name} ({c.employee_id})" for c in cands[:4]),
                                                 "Use the employee ID to choose."))
                    continue
                e = cands[0]
                if how == "word":
                    notes.append(f"'{line[_s:_e]}' was read as {e.name} ({e.employee_id})")
                if (e.employee_id, e.name) not in ids:
                    ids.append((e.employee_id, e.name))
            keep: list[date] = []
            for d in sorted(set(ds)):
                if not (first <= d <= last):
                    notes.append(f"{d:%d %b %Y} is outside {first:%B %Y} and was not included")
                elif d.weekday() >= 5:
                    notes.append(f"{d:%a %d %b} is a weekly off and was not included")
                else:
                    keep.append(d)
            if ids and keep:
                out.requests.append(LeaveRequest(no, line, tuple(ids), tuple(keep), mode, tuple(dict.fromkeys(notes))))
            elif ids:
                out.issues.append(LeaveIssue(no, line, "No working day left in these dates: " + "; ".join(notes),
                                             "Choose Monday to Friday dates inside the roster month."))
    return out


@dataclass(frozen=True)
class LeaveDeskResult:
    ok: bool
    applied: int  # leave days applied (people x days)
    mode: str  # in-place | regenerated | rejected | nothing
    teams: tuple[str, ...]
    reasons: tuple[str, ...]


def apply_leave_requests(session, parse: LeaveParse) -> LeaveDeskResult:
    """Apply every understood request as ONE undoable step. Adds and removals are validated together; if the hard rules refuse
    the in-place edit, adds are recalculated for the affected teams only (the normal leave behaviour). Nothing is committed
    unless the result validates."""
    add: dict[str, set[date]] = {}
    rem: dict[str, set[date]] = {}
    for r in parse.requests:
        tgt = add if r.mode == "add" else rem
        for eid, _n in r.employees:
            tgt.setdefault(eid, set()).update(r.dates)
    n = sum(len(v) for v in add.values()) + sum(len(v) for v in rem.values())
    if not add and not rem:
        return LeaveDeskResult(False, 0, "nothing", (), ("There is no understood leave request to apply.",))
    cand, rep = session.apply_edit(leave_add=add or None, leave_remove=rem or None, reason="Leave Desk")
    if cand is not None:
        return LeaveDeskResult(True, n, "in-place", (), ())
    if not add or rem:  # removals can always be retried one kind at a time
        why = tuple(i.message for i in rep.errors[:3])
        return LeaveDeskResult(False, 0, "rejected", (), why or ("The hard rules refused this change.",))
    ids = set(add)
    days = set().union(*add.values())
    uniform = all(v == days for v in add.values())
    if not uniform:  # different dates per person: apply group by group so each keeps its own days
        teams: list[str] = []
        done = 0
        for eid, ds in add.items():
            out = session.apply_leave_smart([eid], sorted(ds))
            if not out.ok:
                return LeaveDeskResult(False, done, "rejected", tuple(teams), tuple(out.reasons))
            teams += out.teams
            done += len(ds)
        return LeaveDeskResult(True, done, "regenerated", tuple(dict.fromkeys(teams)), ())
    out = session.apply_leave_smart(sorted(ids), sorted(days))
    return LeaveDeskResult(out.ok, n if out.ok else 0, out.mode, tuple(out.teams), tuple(out.reasons))


def cached_kpis(session) -> dict[str, insights.Kpi]:
    """The dashboard figures for the open roster, computed once per roster version (any edit clears the session cache)."""
    if "kpis" not in session._cache:
        session._cache["kpis"] = insights.kpis(session.roster, session.result.report)
    return session._cache["kpis"]


def cached_fairness(session) -> list[insights.FairnessRow]:
    if "fairness" not in session._cache:
        session._cache["fairness"] = insights.fairness(session.roster)
    return session._cache["fairness"]


def cached_fixes(session) -> list | None:
    """Smart Fix results if they were already computed for this roster, else None. Smart Fix validates the whole roster once
    per candidate, which takes minutes at 10,000 people, so agents and chat never trigger it; the Smart Fix tab does."""
    return session._cache.get("fix")


# ====================================================================== Pre-flight
@dataclass(frozen=True)
class Check:
    key: str
    level: str  # blocker | attention | info | ok
    title: str
    detail: str
    action: str = ""  # regenerate | smart_fix | open_report | save | export | ""
    action_label: str = ""


@dataclass(frozen=True)
class Preflight:
    verdict: str  # ready | attention | blocked
    headline: str
    checks: tuple[Check, ...]

    @property
    def counts(self) -> dict[str, int]:
        c = {"blocker": 0, "attention": 0, "info": 0, "ok": 0}
        for k in self.checks:
            c[k.level] += 1
        return c


def preflight(session) -> Preflight:
    """Read the roster the way a careful manager would before sending it out. Every line is computed from the roster."""
    r, res = session.roster, session.result
    if r is None or res is None or res.report is None:
        return Preflight("blocked", "There is no roster to check yet.", (
            Check("none", "blocker", "No roster", "Import a workbook and generate a roster first."),))
    rep = res.report
    out: list[Check] = []
    if session.is_stale:
        out.append(Check("stale", "blocker", "Settings changed after this roster was made",
                         "Employees, month or rules were changed. Regenerate so the roster matches them.",
                         "regenerate", "Regenerate"))
    if rep.errors:
        first = "; ".join(i.message for i in rep.errors[:2])
        out.append(Check("hard", "blocker", f"{len(rep.errors)} hard-rule violation(s)", first, "open_report", "See details"))
    else:
        out.append(Check("hard", "ok", "No hard-rule violations", f"{rep.checks_run:,} independent checks passed."))
    k = cached_kpis(session)
    un = k["unassigned"].rows
    if un:
        names = ", ".join(f"{x[1]} ({x[4]})" for x in un[:4]) + (f" and {len(un) - 4} more" if len(un) > 4 else "")
        out.append(Check("unassigned", "attention", f"{len(un)} employee(s) without a shift", names, "open_report", "See who"))
    else:
        out.append(Check("unassigned", "ok", "Everyone has shifts", f"{len(r.employees)} employee(s) assigned or explained."))
    short = k["under"].rows
    if short:
        fixes = cached_fixes(session)
        out.append(Check("short", "attention", f"{len(short)} understaffed shift-day(s)",
                         ("Smart Fix has not been run yet: open it to see verified ways to close the gaps." if fixes is None
                          else f"Smart Fix found {len(fixes)} verified way(s) to close gaps." if fixes
                          else "Smart Fix found no safe change within the rules; adjusting targets or adding people would help."),
                         "smart_fix", "Open Smart Fix"))
    else:
        out.append(Check("short", "ok", "Staffing targets met",
                         k["coverage"].value + " of required head-count covered."))
    notes = len(rep.warnings)
    if notes:
        out.append(Check("notes", "info", f"{notes} rotation note(s)",
                         "Soft preferences (for example a week that repeats a shift). They do not block export.",
                         "open_report", "See notes"))
    odd = [o for row in cached_fairness(session) for o in row.outliers]
    if odd:
        out.append(Check("fair", "attention", f"{len(odd)} workload difference(s) among comparable peers", "; ".join(odd[:2]),
                         "open_report", "See workload"))
    else:
        out.append(Check("fair", "ok", "Workload is even among comparable peers",
                         "People with leave, fixed shifts or part-month dates are explained, not compared."))
    if session.save_state != "Saved":
        out.append(Check("save", "info", f"Roster is {session.save_state.lower()}", "It is not in Saved rosters yet.",
                         "save", "Save to Saved rosters"))
    blockers = [c for c in out if c.level == "blocker"]
    attention = [c for c in out if c.level == "attention"]
    if blockers:
        verdict, head = "blocked", f"Not ready: {len(blockers)} blocking item(s)."
    elif attention:
        verdict, head = "attention", f"Ready to export, with {len(attention)} item(s) worth a look."
    else:
        verdict, head = "ready", "Ready to export. Nothing needs attention."
    return Preflight(verdict, head, tuple(out))


# ====================================================================== Autopilot helpers
def unique_path(folder: Path, name: str) -> Path:
    """folder/name, or folder/name (2) when it exists - the autopilot never overwrites a file."""
    p = Path(folder) / name
    if not p.exists():
        return p
    stem, suf = p.stem, p.suffix
    i = 2
    while (Path(folder) / f"{stem} ({i}){suf}").exists():
        i += 1
    return Path(folder) / f"{stem} ({i}){suf}"


def autopilot_steps(session) -> list[str]:
    """What the autopilot will do, in order, for the confirmation dialog."""
    r = session.roster
    if r is None:
        return []
    y, m = (r.info.year + (r.info.month == 12), r.info.month % 12 + 1)
    return [f"Carry employees, rules and rotation history forward to {date(y, m, 1):%B %Y} (expired leave is dropped)",
            "Generate the roster with the independent validator",
            "Run the pre-flight check",
            "Save it to Saved rosters (a different saved roster is never replaced)",
            "Export the complete roster and report workbook to the folder you choose"]


def employee_summary(roster, e: Employee) -> str:
    t = analytics.employee_totals(roster, e.employee_id)
    weeks = roster.week_shifts.get(e.employee_id, {})
    plan = ", ".join(f"{d:%d %b} {s.value}" for d, s in sorted(weeks.items())[:6]) or "no weekly shifts"
    leave = sum(1 for c in roster.codes[e.employee_id] if c == LV)
    return (f"{e.name} ({e.employee_id}), {e.team}, {e.location or 'no location'}. Week by week: {plan}. "
            f"{t.workdays} working day(s), {t.hours:g} planned hours, {t.s3} night day(s), {leave} leave day(s), "
            f"{t.wo} weekly off day(s).")


__all__ = ["Check", "LeaveDeskResult", "LeaveIssue", "LeaveParse", "LeaveRequest", "Preflight", "apply_leave_requests",
           "autopilot_steps", "cached_fairness", "cached_fixes", "cached_kpis", "employee_summary", "parse_leave_requests", "preflight", "unique_path"]
