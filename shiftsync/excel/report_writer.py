"""Monthly analytical report workbook. Renders the tables of ``services.report`` (one calculation, many views).

Sheets (only those that have content are written): Monthly Summary, Employee Roster, Location Analysis, Shift Analysis,
Weekly Analysis, Employee Summary, Leave Summary, Coverage and Exceptions, Rotation History.
"""

from __future__ import annotations

from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from ..domain.roster import Roster
from ..domain.shift import SHIFT_ORDER
from ..services.report import Report, Table
from .writer import FILLS, FONT_COLORS, HEAD_FILL, HEAD_FONT, NAVY, _col, _roster_sheet, _setup_print, _Sheet

SHEET_ORDER = ("Monthly Summary", "Employee Roster", "Location Analysis", "Shift Analysis", "Weekly Analysis",
               "Employee Summary", "Leave Summary", "Coverage and Exceptions", "Rotation History")
_TITLE_FONT = Font(bold=True, size=13, color=NAVY)
_BOLD = Font(bold=True)
_NOTE = Font(italic=True, color="595959")
_WRAP = Alignment(wrap_text=True, vertical="top")
_SHIFT_FILL = {s.value: FILLS[s.value] for s in SHIFT_ORDER}


def _val(v):
    if isinstance(v, date) and not isinstance(v, datetime):
        return datetime(v.year, v.month, v.day)
    return v


def _widths(tables: list[Table], minimum: int = 10, cap: int = 60) -> list[int]:
    n = max((len(t.headers) for t in tables), default=0)
    w = [minimum] * n
    for t in tables:
        for i, h in enumerate(t.headers):
            w[i] = max(w[i], min(cap, len(str(h)) + 2))
        for row in t.rows[:400]:
            for i, v in enumerate(row):
                w[i] = max(w[i], min(cap, len(str(v)) + 2))
    return w


def _write_tables(wb: Workbook, title: str, tables: list[Table], *, intro: list[tuple[str, str]] | None = None,
                  extra: list[Table] | None = None) -> None:
    """First table starts at row 1 (frozen header + filter). Further tables follow after a gap."""
    s = _Sheet(wb, title, "A2")
    ws = s.ws
    all_tables = tables + (extra or [])
    for i, w in enumerate(_widths(all_tables), start=1):
        ws.column_dimensions[_col(i)].width = w
    first = tables[0]
    first_rows = 1 + len(first.rows)
    _header(s, first)
    for row in first.rows:
        _row(s, first, row)
    ws.auto_filter.ref = f"A1:{_col(len(first.headers))}{first_rows}"
    for t in tables[1:] + (extra or []):
        ws.append([])
        ws.append([s.cell(t.title, font=_TITLE_FONT)])
        if t.note:
            ws.append([s.cell(t.note, font=_NOTE)])
        _header(s, t)
        for row in t.rows:
            _row(s, t, row)
    _setup_print(ws)


def _header(s: _Sheet, t: Table) -> None:
    cells = []
    for i, h in enumerate(t.headers):
        fill = _SHIFT_FILL.get(str(h)[:2]) if i in t.shift_cols and str(h)[:2] in _SHIFT_FILL else None
        if fill:
            cells.append(s.cell(h, font=Font(bold=True, color=FONT_COLORS[str(h)[:2]]), fill=fill,
                                align=Alignment(horizontal="center", wrap_text=True)))
        else:
            cells.append(s.cell(h, font=HEAD_FONT, fill=HEAD_FILL, align=Alignment(horizontal="center", wrap_text=True)))
    s.ws.append(cells)


def _row(s: _Sheet, t: Table, row: tuple) -> None:
    out = []
    for i, v in enumerate(row):
        v = _val(v)
        if i in t.shift_cols and isinstance(v, str) and v in _SHIFT_FILL:
            out.append(s.cell(v, font=Font(bold=True, color=FONT_COLORS[v]), fill=FILLS[v],
                              align=Alignment(horizontal="center")))
        elif isinstance(v, float):
            out.append(s.cell(v, fmt="0.00"))
        elif isinstance(v, str) and len(v) > 70:
            out.append(s.cell(v, align=_WRAP))
        else:
            out.append(s.cell(v))
    s.ws.append(out)


def _summary_sheet(wb: Workbook, rep: Report, roster: Roster) -> None:
    s = _Sheet(wb, "Monthly Summary", None)
    ws = s.ws
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 44
    for c in "CDEFGHIJ":
        ws.column_dimensions[c].width = 16
    ws.append([s.cell(f"ShiftSync monthly report – {rep.title}", font=_TITLE_FONT)])
    ws.append([s.cell(f"Generated {roster.generated_at:%Y-%m-%d %H:%M} · source: {roster.source_name or 'n/a'}",
                      font=_NOTE)])
    ws.append([])
    for k, v in rep.summary:
        ws.append([s.cell(k, font=_BOLD), s.cell(v)])
    ws.append([s.cell("Hard-rule violations", font=_BOLD), s.cell(str(rep.hard_count))])
    ws.append([s.cell("Soft / advisory items", font=_BOLD), s.cell(str(rep.soft_count))])
    for key in ("shift_summary", "compliance_summary", "comparison"):
        t = rep.table(key)
        if t is None or not t.rows:
            continue
        ws.append([])
        ws.append([s.cell(t.title, font=_TITLE_FONT)])
        _header(s, t)
        for row in t.rows:
            _row(s, t, row)
    _setup_print(ws, title_rows="1:1", landscape=False)


def build_report_workbook(roster: Roster, rep: Report, *, include_roster: bool, filter_note: str = "") -> Workbook:
    """`rep` must be the unfiltered report of `roster`. Sheets without content are not created."""
    wb = Workbook(write_only=True)
    _summary_sheet(wb, rep, roster)
    if include_roster:
        _roster_sheet(wb, roster, filter_note, title="Employee Roster")

    def tabs(*keys: str) -> list[Table]:
        out = []
        for k in keys:
            t = rep.table(k)
            if t is not None and t.rows:
                out.append(t)
        return out

    loc = tabs("location_summary", "location_teams", "team_shortage")
    if loc:
        _write_tables(wb, "Location Analysis", loc)
    sh = tabs("shift_summary", "shift_weekly", "shift_daily")
    if sh:
        _write_tables(wb, "Shift Analysis", sh)
    wk = tabs("weekly", "weekly_locations", "weekly_employees")
    if wk:
        _write_tables(wb, "Weekly Analysis", wk)
    emp = tabs("employees")
    if emp:
        _write_tables(wb, "Employee Summary", emp)
    leave = tabs("leave")
    if leave:
        _write_tables(wb, "Leave Summary", leave)
    exc = tabs("compliance", "coverage_gaps")
    if exc:
        _write_tables(wb, "Coverage and Exceptions", exc)
    rot = tabs("rotation_history")
    if rot:
        _write_tables(wb, "Rotation History", rot)
    return wb
