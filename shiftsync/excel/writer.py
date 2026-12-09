"""Professional roster workbook (openpyxl, write-only streaming; values are Python-computed, no formulas)."""

from __future__ import annotations

from collections import defaultdict
from copy import copy
from datetime import date, datetime, timedelta

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.properties import PageSetupProperties

from .. import RULES_VERSION, __version__
from ..domain.employee import format_date_ranges
from ..domain.policies import FridayMode, WeekendPolicy
from ..domain.roster import Roster
from ..domain.shift import (
    CODE_LABELS,
    LV,
    NA,
    S2A,
    SHIFT_DEFS,
    WO,
    WORK_CODES,
    XO,
    Shift,
    elapsed_hours,
    get_tz,
    interval_for,
    shift_of_code,
)
from ..scheduling.validator import ValidationReport
from ..services import analytics
from .safety import looks_like_formula

SHEETS = ["Roster", "Team Summary", "Employee Rotation", "Assignment Detail", "Shift Timings & Policy",
          "Validation & Exceptions", "Employees", "Rotation History", "Coverage", "Policy"]

NAVY = "1F3A5F"
FILLS = {
    "S1": "BDD7EE", "S2": "FFE699", "S3": "D5C6F0", S2A: "FFD966", WO: "D9D9D9", LV: "F8CBAD", NA: "EDEDED", XO: "F4B183",
}
FONT_COLORS = {"S1": "1F4E79", "S2": "7F6000", "S3": "4B2E83", S2A: "7F6000", WO: "595959", LV: "843C0C", NA: "808080", XO: "843C0C"}
HEAD_FILL = PatternFill("solid", fgColor=NAVY)
HEAD_FONT = Font(bold=True, color="FFFFFF", name="Calibri")
THIN = Side(style="thin", color="BFBFBF")
MED = Side(style="medium", color="1F3A5F")
CENTER = Alignment(horizontal="center", vertical="center")
WRAP = Alignment(wrap_text=True, vertical="top")
MON_BORDER = Border(left=MED)


class _Sheet:
    """Small write-only helper that keeps cell styling terse and forces string cells for user text."""

    def __init__(self, wb: Workbook, title: str, freeze: str | None = "A2"):
        self.ws = wb.create_sheet(title)
        if freeze:
            self.ws.freeze_panes = freeze  # must be set before the first row is streamed

    def cell(self, value, *, font=None, fill=None, fmt=None, align=None, border=None):
        c = WriteOnlyCell(self.ws, value=value)
        if isinstance(value, str):
            c.data_type = "s"  # never let Excel treat user text as a formula
            if looks_like_formula(value):
                c.quotePrefix = True
        if not fmt and isinstance(value, datetime):
            fmt = "yyyy-mm-dd" if (value.hour, value.minute, value.second) == (0, 0, 0) else "yyyy-mm-dd hh:mm"
        if not (font or fill or fmt or align or border):
            return c
        # StyleArray holds indices into THIS workbook's style tables, so the cache must live on the workbook itself
        cache = self.ws.parent.__dict__.setdefault("_shiftsync_style_cache", {})
        key = (font, fill, fmt, align, border, c.quotePrefix)
        cached = cache.get(key)
        if cached is None:
            if font:
                c.font = font
            if fill:
                c.fill = PatternFill("solid", fgColor=fill) if isinstance(fill, str) else fill
            if fmt:
                c.number_format = fmt
            if align:
                c.alignment = align
            if border:
                c.border = border
            cache[key] = copy(c._style)
        else:
            c._style = copy(cached)
        return c

    def header(self, labels, widths=None):
        if widths:
            for i, w in enumerate(widths, start=1):
                self.ws.column_dimensions[_col(i)].width = w
        self.ws.append([self.cell(h, font=HEAD_FONT, fill=HEAD_FILL, align=CENTER) for h in labels])

    def row(self, values, **kw):
        if kw:
            self.ws.append([self.cell(v, **kw) for v in values])
            return
        # No styling requested: hand plain numbers/strings straight to openpyxl (much faster); only dates (need a number
        # format) and formula-looking text (must be forced to a string cell) go through the styled path.
        self.ws.append([v if (v is None or isinstance(v, (int, float, bool)) or (isinstance(v, str) and not looks_like_formula(v)))
                        else self.cell(v) for v in values])


def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _setup_print(ws, title_rows="1:1", landscape=True):
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.paperSize = 9  # A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.print_title_rows = title_rows
    ws.page_margins.left = ws.page_margins.right = 0.4


def build_workbook(roster: Roster, report: ValidationReport, *, source_sha256: str = "",
                   soft_gap_ack: bool = False, filter_note: str = "") -> Workbook:
    wb = Workbook(write_only=True)
    _roster_sheet(wb, roster, filter_note)
    cov = analytics.coverage_rows(roster)
    _team_summary(wb, roster, cov)
    _rotation_sheet(wb, roster, report)
    _assignment_detail(wb, roster)
    _policy_sheet(wb, roster, source_sha256)
    _validation_sheet(wb, roster, report, soft_gap_ack)
    _employees_sheet(wb, roster)
    _history_sheet(wb, roster)
    _coverage_sheet(wb, roster)
    _policy_config_sheet(wb, roster)
    return wb


# -------------------------------------------------------------------- 1. Roster
def _roster_sheet(wb: Workbook, roster: Roster, filter_note: str, title: str = "Roster") -> None:
    s = _Sheet(wb, title, "E2")
    ws = s.ws
    dates = roster.dates
    n_fixed = 4
    ws.column_dimensions["A"].width = 13
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 18
    ws.column_dimensions["D"].width = 15
    for i in range(len(dates)):
        ws.column_dimensions[_col(n_fixed + 1 + i)].width = 6.3
    for j in range(7):
        ws.column_dimensions[_col(n_fixed + len(dates) + 1 + j)].width = 9
    hdr = [s.cell(h, font=HEAD_FONT, fill=HEAD_FILL, align=CENTER) for h in
           ("Employee ID", "Employee Name", "Team", "Location")]
    for d in dates:
        c = s.cell(datetime(d.year, d.month, d.day), font=HEAD_FONT,
                   fill=("7F7F7F" if d.weekday() >= 5 else NAVY), fmt="dd ddd", align=Alignment(horizontal="center", wrap_text=True))
        if d.weekday() == 0:
            c.border = Border(left=MED)
        hdr.append(c)
    for lab in ("S1", "S2", "S3", "Workdays", "WO", "Other", "Hours"):
        hdr.append(s.cell(lab, font=HEAD_FONT, fill=HEAD_FILL, align=CENTER))
    ws.append(hdr)
    code_fonts: dict = {}
    for e in roster.employees:
        codes = roster.codes[e.employee_id]
        row = [s.cell(e.employee_id), s.cell(e.name), s.cell(e.team), s.cell(e.location)]
        for d, code in zip(dates, codes, strict=True):
            c = s.cell(code, font=code_fonts.get(code) or code_fonts.setdefault(
                code, Font(bold=code in WORK_CODES, color=FONT_COLORS.get(code, "000000"), size=9)),
                fill=FILLS.get(code), align=CENTER, border=MON_BORDER if d.weekday() == 0 else None)
            row.append(c)
        t = analytics.employee_totals(roster, e.employee_id)
        for v in (t.s1, t.s2, t.s3, t.workdays, t.wo, t.other):
            row.append(s.cell(v, align=CENTER, fmt="0"))
        row.append(s.cell(t.hours, align=CENTER, fmt="0.00"))
        ws.append(row)
    ws.append([])
    if filter_note:
        ws.append([s.cell(filter_note, font=Font(bold=True, color="C00000"))])
    ws.append([s.cell("Legend", font=Font(bold=True))])
    for code in ("S1", "S2", "S3", S2A, WO, LV, NA, XO):
        if code == S2A and not (roster.policy.weekend_policy == WeekendPolicy.STRICT_CALENDAR
                                and roster.policy.friday_mode == FridayMode.ALTERNATE):
            continue
        if code == XO and not (roster.policy.weekend_policy == WeekendPolicy.STRICT_CALENDAR
                               and roster.policy.friday_mode == FridayMode.EXEMPT):
            continue
        txt = CODE_LABELS[code]
        if code in ("S1", "S2", "S3"):
            txt += f"  {SHIFT_DEFS[Shift(code)].text}"
        ws.append([s.cell(code, fill=FILLS[code], align=CENTER, font=Font(bold=True, color=FONT_COLORS[code])),
                   s.cell(txt)])
    ws.auto_filter.ref = f"A1:{_col(n_fixed + len(dates) + 7)}{1 + len(roster.employees)}"
    _setup_print(ws)
    ws.print_title_cols = "A:D"


# -------------------------------------------------------------- 2. Team Summary
def _team_summary(wb: Workbook, roster: Roster, cov) -> None:
    s = _Sheet(wb, "Team Summary", "D2")
    s.header(["Team", "Location", "Date", "Weekday", "Week Start", "S1", "S2", "S3", "Working", "Off/Other",
              "Available", "S1 Target", "S2 Target", "S3 Target", "S1 Short", "S2 Short", "S3 Short",
              "S1 Min", "S2 Min", "S3 Min", "S1 Max", "S2 Max", "S3 Max", "Hard limits"],
             [20, 16, 12, 10, 12] + [8] * 19)
    for r in cov:
        weekend = r.on_date.weekday() >= 5
        fill = "EDEDED" if weekend else None
        hard = "n/a" if weekend else ("VIOLATION" if any(r.hard_violation(i) for i in range(3)) else "OK")
        vals = [r.team, r.location, datetime(r.on_date.year, r.on_date.month, r.on_date.day), f"{r.on_date:%a}",
                datetime(r.monday.year, r.monday.month, r.monday.day), *r.counts, r.working, r.off, r.available,
                *[("" if t is None else t) for t in r.target],
                *[(r.shortage(i) if r.target[i] is not None else "") for i in range(3)],
                *[("" if t is None else t) for t in r.minimum], *[("" if t is None else t) for t in r.maximum], hard]
        row = []
        for i, v in enumerate(vals):
            fmt = "yyyy-mm-dd" if i in (2, 4) else None
            f = Font(bold=True, color="C00000") if (v == "VIOLATION" or (14 <= i <= 16 and isinstance(v, int) and v > 0)) else None
            row.append(s.cell(v, fmt=fmt, fill=fill, font=f))
        s.ws.append(row)
    s.ws.auto_filter.ref = f"A1:X{1 + len(cov)}"
    _setup_print(s.ws)


# ----------------------------------------------------------- 3. Employee Rotation
def _rotation_sheet(wb: Workbook, roster: Roster, report: ValidationReport) -> None:
    s = _Sheet(wb, "Employee Rotation", "C2")
    s.header(["Employee ID", "Employee Name", "Team", "Location", "Week Start (Mon)", "Dates in month",
              "Weekly Shift", "Workdays", "Partial week", "Previous week shift", "Rotation", "Exception / reason",
              "Cumulative S1 weeks", "Cumulative S2 weeks", "Cumulative S3 weeks", "History", "Phone Number"],
             [13, 22, 18, 14, 14, 16, 11, 9, 10, 12, 18, 40, 12, 12, 12, 22, 18])
    blocks = {w.monday: w for w in roster.info.weeks}
    first = roster.info.first
    exc_reason = {(eid, m): why for eid, m, why in report.rotation_exceptions}
    for e in roster.employees:
        hist = roster.history.get(e.employee_id)
        obs = analytics.observed_week_shifts(roster, e.employee_id)
        prev_shift = hist.shift if hist and hist.week_start + timedelta(days=7) == min(obs, default=date.max) else None
        cum = list(hist.counts) if hist else [0, 0, 0]
        known = "from Rotation History" if hist else "none: counts cover this month only"
        for monday in sorted(blocks):
            blk = blocks[monday]
            sh = obs.get(monday)
            wd = sum(1 for d in blk.dates if roster.codes[e.employee_id][(d - first).days] in WORK_CODES)
            if sh is None:
                continue
            if hist is None or monday > hist.week_start:
                cum[sh.idx] += 1
            if prev_shift is None:
                rot = "start of sequence"
            elif sh == prev_shift.next():
                rot = "cyclic"
            elif sh == prev_shift:
                rot = "REPEAT"
            else:
                rot = "non-cyclic"
            why = exc_reason.get((e.employee_id, monday), "")
            s.row([e.employee_id, e.name, e.team, e.location, datetime(monday.year, monday.month, monday.day),
                   f"{blk.dates[0]:%d %b}-{blk.dates[-1]:%d %b}", sh.value, wd, "Yes" if blk.is_partial else "No",
                   prev_shift.value if prev_shift else "", rot, why, *cum, known, e.phone])
            prev_shift = sh
    _setup_print(s.ws)


# -------------------------------------------------------------- 4. Assignment detail
def _assignment_detail(wb: Workbook, roster: Roster) -> None:
    s = _Sheet(wb, "Assignment Detail", "C2")
    s.header(["Employee ID", "Employee Name", "Date", "Weekday", "Status", "Shift", "Start (local)", "End (local)",
              "Timezone", "Elapsed hours", "Notes"], [13, 22, 12, 9, 8, 7, 18, 18, 14, 9, 52])
    pol = roster.policy
    tz = get_tz(pol.timezone)
    last = roster.info.last
    for e in roster.employees:
        for d, code in zip(roster.dates, roster.codes[e.employee_id], strict=True):
            sh = shift_of_code(code)
            start = end = hrs = None
            note = ""
            if code in WORK_CODES:
                iv = interval_for(d, code, tz, pol.friday_alt_end)
                if iv:
                    st, en = iv
                    start = st.replace(tzinfo=None)
                    end = en.replace(tzinfo=None)
                    hrs = round(elapsed_hours(st, en), 2)
                    notes = []
                    if en.date() > d:
                        notes.append("ends next day")
                    if en.date() > last:
                        notes.append("ends in the NEXT MONTH (carried forward)")
                    if d.weekday() == 4 and en.date().weekday() == 5:
                        notes.append("FRIDAY CARRY-OVER: ends Saturday 00:30 (roster-date weekend policy, acknowledged)")
                    if code == S2A:
                        notes.append("approved Friday alternate evening timing (shorter than standard S2)")
                    note = "; ".join(notes)
            elif code == XO:
                note = "approved exception: Friday S2 exemption"
            elif code == WO:
                note = "weekly off (roster-date)"
            elif code == LV:
                note = "approved leave"
            elif code == NA:
                note = "not employed / inactive"
            s.row([e.employee_id, e.name, datetime(d.year, d.month, d.day), f"{d:%a}", code,
                   sh.value if sh else "", start, end, pol.timezone if start else "", hrs, note])
    ws = s.ws
    _setup_print(ws)


# --------------------------------------------------------- 5. Shift timings & policy
def _policy_sheet(wb: Workbook, roster: Roster, source_sha256: str) -> None:
    s = _Sheet(wb, "Shift Timings & Policy")
    s.header(["Item", "Value", "Notes"], [34, 52, 80])
    info, pol, sv = roster.info, roster.policy, roster.solver
    wk_text = {None: "NOT SELECTED", WeekendPolicy.STRICT_CALENDAR: "Strict calendar weekend (no interval touches Sat 00:00 - Mon 00:00)",
               WeekendPolicy.ROSTER_DATE: "Roster-date weekend (Sat/Sun cells WO; Friday S2 ends Sat 00:30 - acknowledged)"}
    def put(a, b="", c=""):
        s.row([a, b, c])
    def sec(title):
        s.ws.append([s.cell(title, font=Font(bold=True, color="FFFFFF"), fill="2F5D8A"), s.cell("", fill="2F5D8A"),
                     s.cell("", fill="2F5D8A")])
    sec("Calendar")
    put("Month / Year", f"{info.label}")
    put("Leap year", "Yes" if info.is_leap else "No", "Gregorian rule from Python calendar.isleap")
    put("Calendar days", info.days, f"{info.first:%a %Y-%m-%d} to {info.last:%a %Y-%m-%d}")
    put("Weekdays (workdays)", info.workdays)
    put("Weekend days (Sat/Sun)", info.weekend_days)
    put("Monday-based week blocks", len(info.weeks), "; ".join(
        f"{w.monday:%d %b}" + (" (partial)" if w.is_partial else "") for w in info.weeks))
    sec("Shift timings (elapsed 9h15m each, in the roster time zone)")
    tz = get_tz(pol.timezone)
    for sh, df in SHIFT_DEFS.items():
        iv = interval_for(info.first, sh.value, tz)
        put(f"{sh.value} {df.label}", df.text, f"elapsed {elapsed_hours(*iv):.2f} h" if iv else "")
    if pol.friday_mode == FridayMode.ALTERNATE and pol.weekend_policy == WeekendPolicy.STRICT_CALENDAR:
        put("S2A Friday alternate", f"15:15-{pol.friday_alt_end:%H:%M}", "Explicit approved exception; shorter than standard S2")
    put("Time zone", pol.timezone)
    put("Roster date rule", "Roster date = local START date", "S2 ends on the following calendar day; S3 starts just after midnight.")
    sec("Policy")
    put("Weekend policy", wk_text[pol.weekend_policy])
    put("Friday S2 rule", pol.friday_mode.value, "Only applies to the strict calendar weekend")
    put("Rotation mode", pol.rotation_mode.value)
    put("Allocation priority", "S1, then S2, then S3", "Remainders go to S1 first, then S2")
    put("Overflow shift", pol.overflow_shift.value, "Residual employees beyond S1/S2 targets")
    put("Pooling", pol.pool_by.value)
    put("Minimum rest hours", "not checked" if pol.min_rest_hours is None else f"{pol.min_rest_hours:g}",
        "Organisational default - NOT a statutory compliance claim")
    put("Maximum weekly hours", "not checked" if pol.max_weekly_hours is None else f"{pol.max_weekly_hours:g}",
        "Elapsed shift hours; paid hours and breaks are not modelled")
    put("Repeat exceptions (employee IDs)", ", ".join(sorted(pol.repeat_exceptions)) or "none")
    sec("Rotation anchor")
    put("Anchor strategy", sv.anchor_strategy)
    put("Anchor Monday", sv.anchor_date.isoformat() if sv.anchor_date else "")
    put("Continuation", "Upload this workbook next month", "Rotation History sheet carries stable IDs, last week shift, counts and last shift end")
    sec("Solver")
    put("Strategy", sv.strategy, "ROUND_ROBIN = deterministic grouped rotation; CP_SAT = local OR-Tools constraint solver (offline)")
    put("Status", sv.status)
    put("Solve time (s)", round(sv.seconds, 3))
    for k, v in sv.parameters.items():
        put(f"Parameter: {k}", v)
    if sv.fallback_reason:
        put("Fallback", sv.fallback_reason)
    for n in sv.notes:
        put("Solver note", n)
    for w in roster.warnings:
        put("Warning", w)
    sec("Provenance")
    put("Generated at", roster.generated_at.isoformat(timespec="seconds"))
    put("Input file", roster.source_name or "n/a")
    put("Input file SHA-256", source_sha256 or "n/a")
    put("Input fingerprint", roster.fingerprint, "SHA-256 of normalised employees, month, policy and coverage")
    put("Rules version", RULES_VERSION)
    put("ShiftSync version", __version__)
    _setup_print(s.ws, landscape=False)


# --------------------------------------------------------- 6. Validation & exceptions
def _validation_sheet(wb: Workbook, roster: Roster, rep: ValidationReport, soft_ack: bool) -> None:
    s = _Sheet(wb, "Validation & Exceptions")
    s.header(["Section / Severity", "Code", "Employee ID", "Date / Week", "Team / Group", "Message"],
             [26, 24, 14, 14, 26, 100])
    def sec(t):
        s.ws.append([s.cell(t, font=Font(bold=True, color="FFFFFF"), fill="2F5D8A")] + [s.cell("", fill="2F5D8A")] * 5)
    sec("Summary")
    s.row(["Result", "VALID" if rep.ok else "INVALID", "", "", "", rep.summary()])
    s.row(["Independent validator", "", "", "", "", f"{rep.checks_run} employee/calendar checks executed"])
    s.row(["Weekend (interval level)", "", "", "", "",
           f"{rep.weekend_touching_intervals} worked interval(s) touch Sat 00:00 - Mon 00:00"])
    s.row(["Soft target gaps acknowledged", "YES" if soft_ack else "no", "", "", "",
           f"{len(rep.soft_gaps)} gap row(s), {rep.total_soft_gap_units} head-count units short"])
    pol = roster.policy
    if pol.weekend_policy == WeekendPolicy.ROSTER_DATE:
        s.row(["Acknowledged policy exception", "ROSTER_DATE", "", "", "",
               "Friday S2 may end Saturday 00:30 (acknowledged before generation)"])
    if pol.friday_mode != FridayMode.NONE and pol.weekend_policy == WeekendPolicy.STRICT_CALENDAR:
        s.row(["Approved policy exception", pol.friday_mode.value, "", "", "",
               "Friday S2 alternate timing (S2A)" if pol.friday_mode == FridayMode.ALTERNATE
               else "Friday S2 exemption (XO): Friday off for evening-week employees"])
    sec("Hard errors and warnings")
    if not rep.issues:
        s.row(["none", "", "", "", "", "No hard errors or warnings"])
    for i in rep.issues:
        s.row([i.severity.value, i.code, i.employee_id, f"{i.on_date:%Y-%m-%d}" if i.on_date else "", i.group, i.message])
    sec("Soft staffing target gaps (not errors)")
    if not rep.soft_gaps:
        s.row(["none", "", "", "", "", "All soft targets met"])
    for g in rep.soft_gaps[:100_000]:
        s.row(["SOFT GAP", g.shift, "", f"{g.on_date:%Y-%m-%d}", g.group,
               f"target {g.target}, actual {g.actual}, short {g.gap}"])
    sec("Rotation exceptions")
    if not rep.rotation_exceptions:
        s.row(["none", "", "", "", "", "No rotation exceptions"])
    for eid, monday, why in rep.rotation_exceptions:
        s.row(["EXCEPTION", "ROTATION", eid, f"{monday:%Y-%m-%d}", "", why])
    sec("Manual overrides (this session)")
    if not roster.overrides:
        s.row(["none", "", "", "", "", "No manual overrides"])
    for o in roster.overrides:
        s.row(["OVERRIDE", o.shift.value, o.employee_id, f"{o.week_start:%Y-%m-%d}", "",
               f"{o.reason}  ({o.made_at:%Y-%m-%d %H:%M})"])
    _setup_print(s.ws)


# ------------------------------------------------------------------ 7. Employees
def _employees_sheet(wb: Workbook, roster: Roster) -> None:
    s = _Sheet(wb, "Employees")
    s.header(["Employee ID", "Employee Name", "Team", "Location", "Allowed Shifts", "Fixed Shift", "Start Date",
              "End Date", "Active", "Phone Number", "Leave Dates"], [14, 24, 20, 16, 16, 12, 12, 12, 9, 18, 34])
    from ..domain.shift import ALL_SHIFTS
    for e in roster.employees:
        allowed = "" if e.allowed_shifts == ALL_SHIFTS else ",".join(sorted(x.value for x in e.allowed_shifts))
        s.row([e.employee_id, e.name, e.team, e.location, allowed, e.fixed_shift.value if e.fixed_shift else "",
               datetime.combine(e.start_date, datetime.min.time()) if e.start_date else None,
               datetime.combine(e.end_date, datetime.min.time()) if e.end_date else None,
               "Yes" if e.active else "No", e.phone, format_date_ranges(e.leave_dates)])


# ------------------------------------------------------------ 8. Rotation History
def _history_sheet(wb: Workbook, roster: Roster) -> None:
    s = _Sheet(wb, "Rotation History")
    s.header(["Employee ID", "Week Start", "Shift", "Phase", "S1 Count", "S2 Count", "S3 Count", "Last Shift End",
              "Anchor", "Employee Name", "Generated For", "Note"], [14, 12, 8, 8, 10, 10, 10, 20, 12, 22, 14, 60])
    names = {e.employee_id: e.name for e in roster.employees}
    for h in analytics.next_history(roster):
        note = ("Cumulative weeks; a partial week at month end is counted once. "
                + ("Counts include earlier history." if roster.history.get(h.employee_id)
                   else "No earlier history was available: counts cover this roster only."))
        s.row([h.employee_id, datetime(h.week_start.year, h.week_start.month, h.week_start.day), h.shift.value,
               h.phase, *h.counts, h.last_end.replace(tzinfo=None) if h.last_end else None,
               datetime(h.anchor.year, h.anchor.month, h.anchor.day) if h.anchor else None,
               names.get(h.employee_id, ""), f"{roster.info.year}-{roster.info.month:02d}", note],
              )
    # date formats for the date columns would need per-cell formats; apply via helper rows above is acceptable


def _coverage_sheet(wb: Workbook, roster: Roster) -> None:
    s = _Sheet(wb, "Coverage")
    s.header(["Team", "Location", "Week Start", "Date", "S1 Target", "S2 Target", "S3 Target", "S1 Min", "S2 Min",
              "S3 Min", "S1 Max", "S2 Max", "S3 Max"], [20, 16, 12, 12] + [10] * 9)
    for r in roster.coverage.rules:
        vals = [r.team, r.location or "", r.week_start and datetime.combine(r.week_start, datetime.min.time()),
                r.on_date and datetime.combine(r.on_date, datetime.min.time()), *r.target, *r.minimum, *r.maximum]
        s.row(vals)


def _policy_config_sheet(wb: Workbook, roster: Roster) -> None:
    s = _Sheet(wb, "Policy")
    s.header(["Key", "Value", "Notes"], [34, 30, 80])
    for k, v in roster.policy.to_rows():
        if k == "acknowledge_roster_date_carryover":
            continue  # acknowledgements are never carried forward
        s.row([k, v, ""])
    s.row(["generated_for", f"{roster.info.year}-{roster.info.month:02d}", "Month this workbook was generated for"])
    s.row(["next_month_hint", f"{_next_label(roster)}", "Upload this workbook, then select the following month"])
    s.row(["rules_version", RULES_VERSION, ""])
    s.row(["input_fingerprint", roster.fingerprint, ""])


def _next_label(roster: Roster) -> str:
    from ..scheduling.calendar_utils import add_months
    y, m = add_months(roster.info.year, roster.info.month, 1)
    return f"{y}-{m:02d}"


__all__ = ["build_workbook", "SHEETS", "defaultdict"]
