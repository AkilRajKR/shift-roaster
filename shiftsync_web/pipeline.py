"""One request = one run of the existing engine: upload -> repair -> generate -> validate -> summarise / export.

Stateless on purpose (a serverless function keeps nothing between requests), so the browser sends the workbook again for
every action. Limits are explicit and reported in plain words; nothing is cut off silently.
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from shiftsync import APP_NAME, __version__
from shiftsync.domain.shift import Shift
from shiftsync.excel.reader import default_options, import_workbook, inspect_workbook
from shiftsync.excel.safety import UnsafeWorkbookError
from shiftsync.scheduling.calendar_utils import MAX_YEAR, MIN_YEAR
from shiftsync.services import analytics, insights
from shiftsync.services.errors import friendly
from shiftsync.services.export import ExportRefused, export_monthly, report_filename
from shiftsync.services.generate import generate_roster
from shiftsync.services.history_store import HistoryStore
from shiftsync.services.report import ReportFilter, build_visual
from shiftsync.services.session import Session

MAX_UPLOAD_BYTES = int(os.environ.get("SHIFTFLOW_MAX_UPLOAD_BYTES", "4000000"))  # a serverless request body is capped near 4.5 MB
MAX_EMPLOYEES = int(os.environ.get("SHIFTFLOW_MAX_EMPLOYEES", "800"))  # keeps one request (incl. the Excel export) inside the time limit
SOLVER_SECONDS = float(os.environ.get("SHIFTFLOW_SOLVER_SECONDS", "6"))  # the constraint solver keeps its best roster when time is up
EXPORT_KINDS = ("roster", "complete", "report")
DRILL_LIMIT = 200  # rows sent for each KPI drill-down (the total is always sent)


class WebError(Exception):
    """A problem the person can act on. ``status`` is the HTTP status, ``details`` optional extra lines."""

    def __init__(self, message: str, status: int = 400, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.details = details or []


@dataclass
class Run:
    session: Session
    notes: dict[str, Any] = field(default_factory=dict)


def _safe_stem(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", Path(name or "employees").stem).strip(" ._") or "employees"
    return stem[:60]


@contextmanager
def _workbook_file(data: bytes, name: str) -> Iterator[Path]:
    """The upload as a real file for the reader, in a private temporary folder that is always removed."""
    with tempfile.TemporaryDirectory(prefix="shiftflow_") as folder:
        path = Path(folder) / f"{_safe_stem(name)}.xlsx"
        path.write_bytes(data)
        yield path


def parse_month(year: str | int | None, month: str | int | None) -> tuple[int, int]:
    today = date.today()
    try:
        y = int(year) if year not in (None, "") else today.year
        m = int(month) if month not in (None, "") else today.month
    except (TypeError, ValueError) as exc:
        raise WebError("The month could not be read. Choose a month from the list.") from exc
    if not (MIN_YEAR <= y <= MAX_YEAR and 1 <= m <= 12):
        raise WebError(f"Choose a year between {MIN_YEAR} and {MAX_YEAR} and a month from 1 to 12.")
    return y, m


def run(data: bytes, name: str, year: int, month: int) -> Run:
    """Import (auto-repairing repeats), generate and independently validate. Raises WebError with a plain message."""
    if not data:
        raise WebError("No file was received. Choose an .xlsx workbook and try again.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise WebError(f"That file is {len(data) / 1e6:.1f} MB. The web edition accepts up to {MAX_UPLOAD_BYTES / 1e6:.1f} MB; "
                       "use the desktop app for larger workbooks.", 413)
    if not data.startswith(b"PK\x03\x04"):
        raise WebError("That does not look like an Excel .xlsx workbook. Save the file as .xlsx (not .xls or .csv) and try again.")
    with _workbook_file(data, name) as path:
        try:
            insp = inspect_workbook(path)
            opts = default_options(insp)
            imp = import_workbook(path, opts)
        except UnsafeWorkbookError as exc:
            raise WebError(str(exc)) from exc
        except Exception as exc:  # any other read failure gets the plain-language message, never a traceback
            raise WebError(friendly(exc)) from exc
        s = Session(store=HistoryStore(Path(tempfile.gettempdir()) / "shiftflow_unused"))
        s.load_import(path, insp, opts, imp)
    s.set_month(year, month)
    cur = s.imported
    assert cur is not None
    notes: dict[str, Any] = {"summary": insights.import_summary(cur), "fixes": [],
                             "repair": {"merged": 0, "renumbered": 0, "set_aside": 0}}
    if cur.errors and cur.fixable:  # the same one-click repair as the desktop "Fix all & Generate"
        report = s.fix_import()
        cur = s.imported
        assert cur is not None
        notes["fixes"] = [report.sentence(), *cur.fixes]
        notes["repair"] = {"merged": report.merged, "renumbered": report.renumbered, "set_aside": report.set_aside}
    if not cur.can_schedule:
        rows = insights.validation_rows(cur)
        lines = [f"{r['sheet']} row {r['row']}, {r['column']}: {r['reason']} {r['fix']}".strip() for r in rows[:30]]
        if not cur.employees:  # nothing was read: say why in the file's own terms (sheets and columns it has)
            lines += list(insp.warnings)
            lines += [f"Sheet '{sh.name}': {n}" for sh in insp.sheets for n in sh.notes]
            raise WebError("No employee list was found in this workbook. It needs a sheet with at least an employee name "
                           "column and a team column (the template has the exact layout).", 422, lines)
        raise WebError("The workbook cannot be scheduled yet.", 422, lines)
    n = len(cur.employees)
    if n > MAX_EMPLOYEES:
        raise WebError(f"This workbook has {n} employees. The web edition handles up to {MAX_EMPLOYEES} per request so that the "
                       "result arrives in time; use the desktop app for larger rosters.", 413)
    s.set_policy(s.policy.with_(solver_time_limit_s=SOLVER_SECONDS))
    try:
        res = generate_roster(s.build_request())
    except ImportError as exc:  # the optional solver is not installed on this server
        raise WebError("This workbook needs the constraint solver (targets, restrictions or leave), which is not available "
                       "on this server. Use the desktop app, or ask the site owner to enable the solver.", 501) from exc
    except Exception as exc:
        raise WebError(friendly(exc)) from exc
    if res.roster is None and res.report is not None and res.report.errors:  # withheld: name the rules that were broken
        from collections import Counter

        broken = Counter(f"{e.code}: {e.message}" for e in res.report.errors)
        raise WebError("The roster was withheld because it would break a hard rule, so nothing was produced.", 422,
                       [f"{n} x {text}" for text, n in broken.most_common(5)]
                       + [d.message for d in res.diagnostics if getattr(d.severity, "name", "") == "ERROR"][:3])
    if res.roster is None or res.report is None:
        order = {"ERROR": 0, "WARNING": 1}  # the reason first, background notes after it
        diags = sorted(res.diagnostics, key=lambda d: order.get(getattr(d.severity, "name", str(d.severity)).upper(), 2))
        details = [d.message for d in diags[:10]]
        raise WebError("A roster could not be built from this workbook.", 422, details or [res.status])
    s.attach_result(res)
    return Run(s, notes)


# ------------------------------------------------------------------------------------------- JSON
def _cell(v: Any) -> str:
    return "" if v is None else str(v)


def _kpi(k: insights.Kpi) -> dict[str, Any]:
    return {"key": k.key, "label": k.label, "value": k.value, "headers": list(k.headers),
            "rows": [[_cell(c) for c in r] for r in k.rows[:DRILL_LIMIT]], "total": len(k.rows)}


def _visual(s: Session) -> dict[str, Any]:
    rep = s.monthly_report(ReportFilter())
    if rep is None or s.roster is None:
        return {}
    v = build_visual(rep, s.roster, ReportFilter())
    grid: list[list[dict[str, str] | None]] = []
    for ti in range(len(v.grid_teams)):
        row = []
        for wi in range(len(v.grid_weeks)):
            c = v.grid.get((ti, wi))
            row.append({"status": c.status, "text": c.text, "tip": c.tip} if c else None)
        grid.append(row)
    return {
        "verdict": v.verdict, "headline": v.headline,
        "tiles": [{"label": a, "value": b, "small": c, "tone": d} for a, b, c, d in v.tiles],
        "weeks": [{"label": lab, "s1": n[0], "s2": n[1], "s3": n[2]} for lab, n in v.weeks],
        "partial_weeks": v.partial_weeks,
        "locations": [{"name": n, "s1": c[0], "s2": c[1], "s3": c[2]} for n, c in v.locations],
        "team_hours": [{"team": t, "hours": h} for t, h in v.team_hours],
        "leave_weeks": [{"label": lab, "days": n} for lab, n in v.leave_weeks],
        "nights": [{"label": lab, "people": n} for lab, n in v.nights],
        "grid": {"teams": list(v.grid_teams), "weeks": list(v.grid_weeks), "cells": grid},
        "findings": [{"level": f.level, "text": f.text} for f in v.findings],
    }


def summary(r: Run) -> dict[str, Any]:
    s = r.session
    roster, rep = s.roster, s.result.report if s.result else None
    assert roster is not None and rep is not None
    before = r.notes["summary"]  # counted on the workbook as uploaded, before any repair
    imp = s.imported
    assert imp is not None
    after = insights.import_summary(imp)  # counted on what was actually scheduled
    kp = insights.kpis(roster, rep)
    rows = []
    for e in roster.employees:
        t = analytics.employee_totals(roster, e.employee_id)
        rows.append({"id": e.employee_id, "name": e.name, "team": e.team, "location": e.location,
                     "codes": list(roster.codes[e.employee_id]), "days": t.workdays, "hours": round(t.hours, 2)})
    dates = roster.dates
    return {
        "app": APP_NAME, "version": __version__,
        "month": {"year": roster.info.year, "month": roster.info.month, "label": roster.info.label},
        "source": roster.source_name,
        "import": {"total": before.total_records, "scheduled": len(roster.employees), "duplicates": before.duplicates,
                   "invalid_before": before.invalid, **r.notes["repair"],
                   "locations": after.locations, "teams": after.teams, "restricted": after.restricted,
                   "fixes": r.notes["fixes"],
                   "issues": [{"severity": x["severity"], "where": f"{x['sheet']} row {x['row']}, {x['column']}",
                               "reason": x["reason"], "fix": x["fix"]}
                              for x in insights.validation_rows(imp)[:300]]},
        "engine": {"strategy": roster.solver.strategy, "status": roster.solver.status, "seconds": round(roster.solver.seconds, 2)},
        "validation": {"ok": rep.ok, "hard_errors": len(rep.errors), "warnings": len(rep.warnings),
                       "soft_gap_units": rep.total_soft_gap_units, "checks_run": rep.checks_run,
                       "errors": [{"code": i.code, "message": i.message, "employee": i.employee_id,
                                   "date": i.on_date.isoformat() if i.on_date else ""} for i in rep.errors[:100]],
                       "warning_list": [{"code": i.code, "message": i.message, "employee": i.employee_id,
                                         "date": i.on_date.isoformat() if i.on_date else ""} for i in rep.warnings[:100]]},
        "kpis": [_kpi(k) for k in kp.values()],
        "visual": _visual(s),
        "roster": {"dates": [d.isoformat() for d in dates], "weekdays": [d.weekday() for d in dates], "rows": rows,
                   "shifts": {x.value: x.value for x in Shift}},
        "exports": [{"kind": "roster", "label": "Roster workbook"}, {"kind": "complete", "label": "Roster and report"},
                    {"kind": "report", "label": "Report only"}],
    }


# ------------------------------------------------------------------------------------------- export
def export_bytes(r: Run, kind: str, ack_gaps: bool) -> tuple[bytes, str]:
    """The finished workbook as bytes plus its file name. The same checks as the desktop export (hard errors block it)."""
    if kind not in EXPORT_KINDS:
        raise WebError("Unknown download type.")
    s = r.session
    assert s.roster is not None and s.result is not None and s.result.report is not None
    with tempfile.TemporaryDirectory(prefix="shiftflow_out_") as folder:
        dest = Path(folder) / "out.xlsx"
        try:
            export_monthly(kind, s.roster, s.result.report, dest, memo=s._memo, source_sha256=s.imported.sha256 if s.imported is not None else "",
                           allow_overwrite=False, soft_gap_ack=ack_gaps)
        except ExportRefused as exc:
            raise WebError(str(exc), 409) from exc
        except Exception as exc:
            raise WebError(friendly(exc), 500) from exc
        return dest.read_bytes(), report_filename(s.roster, kind)


def template_bytes() -> bytes:
    from shiftsync.excel.template import write_template
    with tempfile.TemporaryDirectory(prefix="shiftflow_tpl_") as folder:
        return write_template(Path(folder) / "ShiftFlow_Employee_Template.xlsx").read_bytes()
