"""Export service: atomic, verified save to a user-chosen path. Never touches the input workbook."""

from __future__ import annotations

import os
import tempfile
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

from ..domain.roster import Roster
from ..excel.writer import SHEETS, build_workbook
from ..scheduling.diagnostics import Diagnostic
from ..scheduling.validator import ValidationReport


class ExportRefused(Exception):
    """Export is not allowed (invalid/stale roster, unacknowledged gaps, would overwrite the input...)."""


def default_filename(roster: Roster) -> str:
    return f"ShiftSync_Roster_{roster.info.year}_{roster.info.month:02d}.xlsx"


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def _atomic_save(build, dest: Path, verify, allow_overwrite: bool, source_path: str | Path | None) -> Path:
    dest = Path(dest)
    if dest.suffix.lower() != ".xlsx":
        raise ExportRefused("The output file must have the .xlsx extension.")
    if source_path and (_same_file(dest, Path(source_path)) or dest.resolve() == Path(source_path).resolve()):
        raise ExportRefused("Refusing to overwrite the input workbook. Choose a different file name.")
    if dest.exists() and not allow_overwrite:
        raise FileExistsError(str(dest))
    if not dest.parent.is_dir():
        raise ExportRefused(f"Folder does not exist: {dest.parent}")
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".shiftsync-", suffix=".xlsx")
    os.close(fd)
    try:
        wb = build()
        wb.save(tmp)
        verify(Path(tmp))
        os.replace(tmp, dest)  # atomic on the same volume
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return dest


def export_roster(roster: Roster, report: ValidationReport, dest: str | Path, *, source_path: str | Path | None = None,
                  source_sha256: str = "", allow_overwrite: bool = False, soft_gap_ack: bool = False,
                  filter_note: str = "") -> Path:
    if not report.ok:
        raise ExportRefused(f"The roster has {len(report.errors)} hard validation error(s); export is blocked. "
                            "Export the diagnostic report instead.")
    if report.soft_gaps and not soft_gap_ack:
        raise ExportRefused("Staffing targets are not fully met; acknowledge the soft target gaps before exporting.")

    def verify(path: Path) -> None:
        verify_roster_file(path, roster)

    return _atomic_save(lambda: build_workbook(roster, report, source_sha256=source_sha256,
                                               soft_gap_ack=soft_gap_ack, filter_note=filter_note),
                        Path(dest), verify, allow_overwrite, source_path)


def verify_roster_file(path: Path, roster: Roster) -> None:
    """Re-open the written file and check structure/values before reporting success."""
    wb = load_workbook(path, read_only=True, data_only=False)
    try:
        if wb.sheetnames != SHEETS:
            raise ExportRefused(f"Written workbook has unexpected sheets: {wb.sheetnames}")
        ws = wb["Roster"]
        rows = ws.iter_rows(min_row=1, max_row=2 + len(roster.employees), values_only=True)
        head = next(rows)
        n = roster.info.days
        dates = head[4:4 + n]
        if len(dates) != n or not all(isinstance(d, datetime) for d in dates):
            raise ExportRefused("Roster header does not contain the expected real date cells.")
        if dates[0].date() != roster.info.first or dates[-1].date() != roster.info.last:
            raise ExportRefused("Roster header dates do not match the selected month.")
        count = 0
        for row in rows:
            if not row or row[0] is None:
                break
            count += 1
        if count != len(roster.employees):
            raise ExportRefused(f"Roster sheet has {count} employee rows, expected {len(roster.employees)}.")
    finally:
        wb.close()


def export_diagnostics(dest: str | Path, year: int, month: int, diagnostics: list[Diagnostic],
                       report: ValidationReport | None, *, source_path: str | Path | None = None,
                       allow_overwrite: bool = False) -> Path:
    """Error/diagnostic workbook for INVALID runs. Clearly NOT a roster."""
    def build() -> Workbook:
        wb = Workbook()
        ws = wb.active
        ws.title = "Diagnostics"
        ws.append([f"NOT A ROSTER - diagnostic report for {year}-{month:02d}, generated "
                   f"{datetime.now():%Y-%m-%d %H:%M}"])
        ws["A1"].font = Font(bold=True, color="C00000", size=13)
        ws.append(["Severity", "Code", "Message", "Suggested action"])
        for c in ws[2]:
            c.font = Font(bold=True)
        for d in diagnostics:
            ws.append([d.severity.value, d.code, d.message, d.hint])
        if report:
            for i in report.issues:
                ws.append([i.severity.value, i.code, i.message, f"{i.employee_id} {i.on_date or ''} {i.group}".strip()])
        for col, w in zip("ABCD", (12, 28, 110, 70), strict=True):
            ws.column_dimensions[col].width = w
        return wb

    return _atomic_save(build, Path(dest), lambda p: load_workbook(p, read_only=True).close(), allow_overwrite, source_path)


def export_import_errors(dest: str | Path, issues, *, source_path: str | Path | None = None,
                         allow_overwrite: bool = False) -> Path:
    def build() -> Workbook:
        wb = Workbook()
        ws = wb.active
        ws.title = "Import Errors"
        ws.append(["Sheet", "Row", "Column", "Severity", "Message"])
        for c in ws[1]:
            c.font = Font(bold=True)
        for i in issues:
            ws.append([i.sheet, i.row or "", i.column, i.severity, i.message])
        for col, w in zip("ABCDE", (22, 8, 18, 10, 110), strict=True):
            ws.column_dimensions[col].width = w
        return wb

    return _atomic_save(build, Path(dest), lambda p: load_workbook(p, read_only=True).close(), allow_overwrite, source_path)


def subset_roster(roster: Roster, employee_ids) -> Roster:
    """The same roster restricted to some employees (for filtered / per-team / per-location / per-shift exports)."""
    from dataclasses import replace

    from ..domain.roster import build_groups, freeze_mapping
    keep = [e for e in roster.employees if e.employee_id in set(employee_ids)]
    if not keep:
        raise ExportRefused("No employees match the current selection, so there is nothing to export.")
    ids = {e.employee_id for e in keep}
    return replace(roster, employees=tuple(keep),
                   codes=freeze_mapping({k: v for k, v in roster.codes.items() if k in ids}),
                   week_shifts=freeze_mapping({k: v for k, v in roster.week_shifts.items() if k in ids}),
                   groups=build_groups(keep, roster.policy.pool_by),
                   overrides=tuple(o for o in roster.overrides if o.employee_id in ids))


def export_selection(roster: Roster, report: ValidationReport, dest: str | Path, employee_ids, note: str, *,
                     source_path: str | Path | None = None, allow_overwrite: bool = False,
                     soft_gap_ack: bool = False) -> Path:
    """Export only the chosen employees. Validity is that of the full roster (already independently validated);
    the workbook states that it is a filtered export so coverage columns are not mistaken for the whole team."""
    sub = subset_roster(roster, employee_ids)
    return export_roster(sub, report, dest, source_path=source_path, allow_overwrite=allow_overwrite,
                         soft_gap_ack=soft_gap_ack, filter_note=f"FILTERED EXPORT: {note} ({len(sub.employees)} of "
                                                                f"{len(roster.employees)} employees)")


def export_report(roster: Roster, report: ValidationReport, dest: str | Path, kind: str, *,
                  source_path: str | Path | None = None, allow_overwrite: bool = False) -> Path:
    """Small stand-alone reports: kind = 'workforce' | 'coverage' | 'exceptions'."""
    from ..excel.safety import looks_like_formula
    from . import analytics, insights

    def txt(v):
        return "'" + v if isinstance(v, str) and looks_like_formula(v) else v

    def build() -> Workbook:
        wb = Workbook(write_only=True)
        ws = wb.create_sheet({"workforce": "Workforce Summary", "coverage": "Coverage Report",
                              "exceptions": "Exceptions"}[kind])
        bold = Font(bold=True)
        from openpyxl.cell import WriteOnlyCell

        def head(labels):
            cells = []
            for h in labels:
                c = WriteOnlyCell(ws, value=h)
                c.font = bold
                cells.append(c)
            ws.append(cells)
        ws.append([f"ShiftSync {kind} report - {roster.info.year}-{roster.info.month:02d}"])
        if kind == "workforce":
            head(["Employee ID", "Name", "Team", "Location", "Phone", "S1", "S2", "S3", "Workdays", "WO", "Other", "Hours"])
            for e in roster.employees:
                t = analytics.employee_totals(roster, e.employee_id)
                ws.append([txt(x) for x in (e.employee_id, e.name, e.team, e.location, e.phone, t.s1, t.s2, t.s3, t.workdays,
                                            t.wo, t.other, t.hours)])
        elif kind == "coverage":
            head(["Team", "Location", "Week of", "Shift", "Required", "Assigned", "Difference", "Status"])
            for c in insights.heatmap(roster, "week"):
                ws.append([txt(c.team), txt(c.location), c.when.isoformat(), c.shift,
                           "" if c.required is None else c.required, c.assigned,
                           "" if c.difference is None else c.difference, c.status])
        else:
            head(["Severity", "Rule", "Detail", "Employee", "Date"])
            for i in [*report.errors, *report.warnings]:
                ws.append([str(i.severity.value if hasattr(i.severity, "value") else i.severity), i.code, txt(i.message),
                           txt(i.employee_id), i.on_date.isoformat() if i.on_date else ""])
            for g in report.soft_gaps:
                ws.append(["SOFT", "TARGET_GAP", f"{g.shift} short by {g.gap} (target {g.target}, assigned {g.actual})",
                           "", g.on_date.isoformat()])
        return wb

    def verify(path: Path) -> None:
        wb = load_workbook(path, read_only=True)
        wb.close()

    return _atomic_save(build, Path(dest), verify, allow_overwrite, source_path)


# ------------------------------------------------------------ monthly report exports
EXPORT_KINDS = {"roster": "Monthly Roster", "report": "Monthly Analytical Report",
                "complete": "Complete Roster and Report"}


def report_filename(roster: Roster, kind: str) -> str:
    """ShiftSync_Roster_2026_12.xlsx | ShiftSync_Report_2026_12.xlsx | ShiftSync_Roster_and_Report_2026_12.xlsx"""
    stem = {"roster": "Roster", "report": "Report", "complete": "Roster_and_Report"}[kind]
    return f"ShiftSync_{stem}_{roster.info.year}_{roster.info.month:02d}.xlsx"


def export_monthly(kind: str, roster: Roster, report: ValidationReport, dest: str | Path, *, prev: Roster | None = None,
                   memo=None, source_path: str | Path | None = None, source_sha256: str = "",
                   allow_overwrite: bool = False, soft_gap_ack: bool = False) -> Path:
    """The single export entry point behind the Export menu.

    roster   -> the existing roster workbook
    report   -> analytical report only (no roster grid), allowed even when the roster has findings, because it documents them
    complete -> Employee Roster grid + all analytical sheets (same safety rules as a roster export)"""
    if kind == "roster":
        return export_roster(roster, report, dest, source_path=source_path, source_sha256=source_sha256,
                             allow_overwrite=allow_overwrite, soft_gap_ack=soft_gap_ack)
    if kind not in ("report", "complete"):
        raise ExportRefused(f"Unknown export type: {kind}")
    if kind == "complete":
        if not report.ok:
            raise ExportRefused(f"The roster has {len(report.errors)} hard validation error(s); export is blocked.")
        if report.soft_gaps and not soft_gap_ack:
            raise ExportRefused("Staffing targets are not fully met; acknowledge the soft target gaps before exporting.")
    from ..excel.report_writer import build_report_workbook
    from .report import build_report

    rep = build_report(roster, report, prev=prev, memo=memo)
    names: list[str] = []

    def build() -> Workbook:
        wb = build_report_workbook(roster, rep, include_roster=kind == "complete")
        names[:] = wb.sheetnames
        return wb

    def verify(path: Path) -> None:
        wb = load_workbook(path, read_only=True, data_only=False)
        try:
            if wb.sheetnames != names or not names:
                raise ExportRefused(f"Written workbook has unexpected sheets: {wb.sheetnames}")
            if kind == "complete":
                rows = [r for r in wb["Employee Roster"].iter_rows(min_row=2, max_row=1 + len(roster.employees),
                                                                   values_only=True) if r and r[0] is not None]
                if len(rows) != len(roster.employees):
                    raise ExportRefused("Employee Roster sheet does not contain every employee.")
        finally:
            wb.close()

    return _atomic_save(build, Path(dest), verify, allow_overwrite, source_path)
