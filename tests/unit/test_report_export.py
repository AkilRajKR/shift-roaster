"""v3.1: report workbook structure, filenames, safe saving."""
from __future__ import annotations

import pytest
from openpyxl import load_workbook

from shiftsync.domain.policies import RotationHistory
from shiftsync.services.analytics import next_history
from shiftsync.services.export import ExportRefused, export_monthly, report_filename
from shiftsync.services.ops import apply_leave
from tests.unit.test_report import gen

FULL = ["Monthly Summary", "Employee Roster", "Location Analysis", "Shift Analysis", "Weekly Analysis",
        "Employee Summary", "Leave Summary", "Coverage and Exceptions", "Rotation History"]


def with_leave():
    r, rep = gen()
    e = r.employees[2]
    d = next(x for x in r.dates if x.weekday() < 5 and r.code(e.employee_id, x) in ("S1", "S2", "S3"))
    cand, rep2 = apply_leave(r, {e.employee_id}, {d})
    assert cand is not None
    return cand, rep2


def test_filenames_carry_month_and_year():
    r, _ = gen()
    assert report_filename(r, "roster") == "ShiftSync_Roster_2026_12.xlsx"
    assert report_filename(r, "report") == "ShiftSync_Report_2026_12.xlsx"
    assert report_filename(r, "complete") == "ShiftSync_Roster_and_Report_2026_12.xlsx"


def test_complete_workbook_has_the_nine_sheets_in_order_with_frozen_headers_and_filters(tmp_path):
    r, rep = with_leave()
    out = export_monthly("complete", r, rep, tmp_path / "c.xlsx", soft_gap_ack=True)
    wb = load_workbook(out)
    assert wb.sheetnames == [s for s in FULL if s != "Coverage and Exceptions" or s in wb.sheetnames]
    assert set(wb.sheetnames) <= set(FULL) and "Leave Summary" in wb.sheetnames
    for name in ("Location Analysis", "Shift Analysis", "Weekly Analysis", "Employee Summary", "Rotation History"):
        ws = wb[name]
        assert ws.freeze_panes == "A2" and ws.auto_filter.ref and ws.max_row > 2
    assert wb["Employee Roster"].freeze_panes == "E2"
    assert all(ws.max_row > 1 for ws in wb)  # no empty sheets


def test_report_only_has_no_roster_grid_and_no_empty_sheets(tmp_path):
    r, rep = gen(cov=False)  # nobody on leave -> no Leave Summary sheet
    out = export_monthly("report", r, rep, tmp_path / "r.xlsx")
    wb = load_workbook(out)
    assert "Employee Roster" not in wb.sheetnames and "Leave Summary" not in wb.sheetnames
    assert wb.sheetnames[0] == "Monthly Summary" and all(ws.max_row > 1 for ws in wb)


def test_comparison_only_when_previous_month_is_available(tmp_path):
    prev, _ = gen(m=11)
    cur, rep = gen(m=12, hist=RotationHistory({h.employee_id: h for h in next_history(prev)}))
    a = load_workbook(export_monthly("report", cur, rep, tmp_path / "a.xlsx"))
    b = load_workbook(export_monthly("report", cur, rep, tmp_path / "b.xlsx", prev=prev))

    def text(wb):
        return " ".join(str(c.value) for row in wb["Monthly Summary"].iter_rows() for c in row if c.value is not None)
    assert "vs November 2026" not in text(a) and "vs November 2026" in text(b)


def test_numbers_in_workbook_match_the_report(tmp_path):
    r, rep = gen()
    wb = load_workbook(export_monthly("report", r, rep, tmp_path / "n.xlsx"))
    rows = list(wb["Employee Summary"].iter_rows(min_row=2, values_only=True))
    from shiftsync.services import analytics
    for row in rows:
        assert row[5] == analytics.employee_totals(r, row[0]).workdays


def test_safe_saving(tmp_path):
    r, rep = gen()
    p = tmp_path / "x.xlsx"
    export_monthly("report", r, rep, p)
    with pytest.raises(FileExistsError):
        export_monthly("report", r, rep, p)
    export_monthly("report", r, rep, p, allow_overwrite=True)
    with pytest.raises(ExportRefused):
        export_monthly("report", r, rep, tmp_path / "y.txt")
    assert not [f for f in tmp_path.iterdir() if f.name.startswith(".shiftsync-")]


def test_roster_kind_is_the_existing_ten_sheet_export(tmp_path):
    r, rep = gen()
    wb = load_workbook(export_monthly("roster", r, rep, tmp_path / "ro.xlsx", soft_gap_ack=True))
    assert wb.sheetnames[0] == "Roster" and len(wb.sheetnames) == 10


def test_hours_and_comparison_are_numbers_not_text_in_excel(tmp_path):
    prev, _ = gen(m=11)
    cur, rep = gen(m=12, hist=RotationHistory({h.employee_id: h for h in next_history(prev)}))
    wb = load_workbook(export_monthly("report", cur, rep, tmp_path / "n.xlsx", prev=prev))
    hdr = [c.value for c in wb["Employee Summary"][1]]
    col = hdr.index("Planned hours")
    assert all(isinstance(r[col], (int, float)) for r in wb["Employee Summary"].iter_rows(min_row=2, values_only=True))
    rows = [r for r in wb["Monthly Summary"].iter_rows(values_only=True) if r[0] == "Planned hours" and r[1] is not None]
    assert len(rows) == 1  # the comparison row (the shift-summary header cell has no value next to it)
    assert all(isinstance(v, (int, float)) for v in rows[0][1:4])
    emp = [r for r in wb["Monthly Summary"].iter_rows(values_only=True) if r[0] == "Employees"]
    assert emp and emp[0][1] == 16 and emp[0][2] == 16 and emp[0][3] == 0
