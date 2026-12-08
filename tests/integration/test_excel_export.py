from __future__ import annotations

import os
from datetime import date, datetime

import pytest
from openpyxl import load_workbook

from shiftsync.domain.employee import Employee
from shiftsync.domain.policies import CoverageRule, CoverageTable, FridayMode, RotationHistory, Strategy
from shiftsync.excel.reader import import_workbook
from shiftsync.excel.writer import SHEETS
from shiftsync.scheduling.calendar_utils import month_info
from shiftsync.services import analytics
from shiftsync.services.export import (
    ExportRefused,
    default_filename,
    export_diagnostics,
    export_import_errors,
    export_roster,
)
from shiftsync.services.generate import GenerateRequest, generate_roster
from tests.conftest import make_emps, roster_date_policy, strict_policy


def gen(emps, y, m, policy=None, coverage=None, history=None):
    r = generate_roster(GenerateRequest(emps, y, m, policy or roster_date_policy(), coverage or CoverageTable(),
                                        history or RotationHistory(), "unit.xlsx"))
    assert r.ok, [d.message for d in r.diagnostics]
    return r


def export(r, tmp_path, name=None, **kw):
    return export_roster(r.roster, r.report, tmp_path / (name or default_filename(r.roster)),
                         soft_gap_ack=True, **kw)


@pytest.mark.parametrize("year,month", [(2027, 2), (2028, 2), (2026, 4), (2026, 12), (2026, 9), (2026, 8), (2100, 2)])
def test_exact_date_columns_types_and_weekdays(tmp_path, year, month):
    r = gen(make_emps(4), year, month)
    path = export(r, tmp_path)
    assert path.name == f"ShiftSync_Roster_{year}_{month:02d}.xlsx"
    wb = load_workbook(path)
    assert wb.sheetnames == SHEETS
    ws = wb["Roster"]
    info = month_info(year, month)
    header = [c.value for c in ws[1]]
    dates = header[4:4 + info.days]
    assert all(isinstance(d, datetime) for d in dates)
    assert [d.date() for d in dates] == list(info.dates)
    assert header[4 + info.days] == "S1"  # nothing between last date and the totals
    assert ws.cell(1, 5).number_format == "dd ddd"
    # weekend columns are WO in every row, and totals reconcile
    for row in ws.iter_rows(min_row=2, max_row=1 + len(r.roster.employees), values_only=True):
        cells = row[4:4 + info.days]
        s1, s2, s3, work, wo, other = row[4 + info.days: 10 + info.days]
        assert wo == info.weekend_days and work == info.workdays and s1 + s2 + s3 == work and other == 0
        for d, c in zip(info.dates, cells):
            assert (c == "WO") == (d.weekday() >= 5)
    assert ws.freeze_panes == "E2" and ws.auto_filter.ref


def test_dashboard_export_parity(tmp_path):
    emps = make_emps(7) + make_emps(5, "Beta", "Pune", prefix="B")
    r = gen(emps, 2026, 12)
    wb = load_workbook(export(r, tmp_path))
    ws = wb["Roster"]
    n = r.roster.info.days
    rows = list(ws.iter_rows(min_row=2, max_row=1 + len(emps), values_only=True))
    assert [x[0] for x in rows] == [e.employee_id for e in r.roster.employees]
    for row, e in zip(rows, r.roster.employees):
        assert tuple(row[4:4 + n]) == tuple(r.roster.codes[e.employee_id])
        t = analytics.employee_totals(r.roster, e.employee_id)
        assert tuple(row[4 + n:10 + n]) == (t.s1, t.s2, t.s3, t.workdays, t.wo, t.other)
    # team summary equals analytics rows
    ts = list(wb["Team Summary"].iter_rows(min_row=2, values_only=True))
    cov = analytics.coverage_rows(r.roster)
    assert len(ts) == len(cov)
    for row, c in zip(ts, cov):
        assert row[0] == c.team and row[2].date() == c.on_date and tuple(row[5:8]) == c.counts
    # assignment detail: one row per employee per day with real timestamps
    ad = list(wb["Assignment Detail"].iter_rows(min_row=2, values_only=True))
    assert len(ad) == len(emps) * n
    s2 = next(x for x in ad if x[4] == "S2")
    assert (s2[7] - s2[6]).total_seconds() == 9.25 * 3600 and s2[8] == "Asia/Kolkata" and s2[9] == 9.25
    # sheets in the required set exist and policy sheet carries provenance
    keys = {row[0]: row[1] for row in wb["Shift Timings & Policy"].iter_rows(min_row=2, values_only=True)}
    assert keys["Leap year"] == "No" and keys["Calendar days"] == 31 and keys["Weekend days (Sat/Sun)"] == month_info(2026, 12).weekend_days == 8
    assert keys["Input fingerprint"] == r.roster.fingerprint


def test_s2_rollover_into_next_month_flagged_in_detail(tmp_path):
    from shiftsync.domain.policies import AnchorStrategy
    r = gen(make_emps(6), 2026, 12, roster_date_policy(anchor_strategy=AnchorStrategy.BASE_MONDAY))
    wb = load_workbook(export(r, tmp_path))
    ad = list(wb["Assignment Detail"].iter_rows(min_row=2, values_only=True))
    roll = [x for x in ad if x[2].date() == date(2026, 12, 31) and x[4] == "S2"]
    assert roll and roll[0][7] == datetime(2027, 1, 1, 0, 30) and "NEXT MONTH" in roll[0][10]
    fri = [x for x in ad if x[4] == "S2" and x[2].weekday() == 4]
    assert fri and "FRIDAY CARRY-OVER" in fri[0][10]


def test_strict_policy_export_labels_alternate_friday(tmp_path):
    r = gen(make_emps(6), 2026, 12, strict_policy(FridayMode.ALTERNATE))
    wb = load_workbook(export(r, tmp_path))
    ad = [x for x in wb["Assignment Detail"].iter_rows(min_row=2, values_only=True) if x[4] == "S2A"]
    assert ad and "alternate" in ad[0][10] and ad[0][7].date() == ad[0][6].date()
    val = [row for row in wb["Validation & Exceptions"].iter_rows(values_only=True)]
    assert any(row[1] == "ALTERNATE" for row in val)


def test_formula_injection_is_neutralised(tmp_path):
    emps = [Employee("E1", "=HYPERLINK(\"http://x\",\"a\")", "+Team", "@Loc"), Employee("E2", "-cmd|' /C calc'!A0", "T", "L")]
    r = gen(emps, 2026, 12)
    wb = load_workbook(export(r, tmp_path))
    for sheet in ("Roster", "Assignment Detail", "Employees", "Employee Rotation"):
        for row in wb[sheet].iter_rows(min_row=2):
            for c in row:
                assert c.data_type != "f", (sheet, c.coordinate)
    ws = wb["Roster"]
    assert ws["B2"].value.startswith("=HYPERLINK") and ws["B2"].data_type == "s"


def test_atomic_save_cleans_temp_files_and_blocks_input_overwrite(tmp_path):
    r = gen(make_emps(4), 2026, 12)
    src = tmp_path / "input.xlsx"
    src.write_bytes(b"original")
    with pytest.raises(ExportRefused):
        export_roster(r.roster, r.report, src, source_path=src, allow_overwrite=True, soft_gap_ack=True)
    assert src.read_bytes() == b"original"
    out = export(r, tmp_path)
    with pytest.raises(FileExistsError):
        export_roster(r.roster, r.report, out, soft_gap_ack=True)
    export_roster(r.roster, r.report, out, soft_gap_ack=True, allow_overwrite=True)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(["input.xlsx", out.name])
    with pytest.raises(ExportRefused):
        export_roster(r.roster, r.report, tmp_path / "x.csv", soft_gap_ack=True)


def test_failed_write_leaves_no_temp_file(tmp_path, monkeypatch):
    r = gen(make_emps(4), 2026, 12)
    import shiftsync.services.export as ex
    monkeypatch.setattr(ex, "build_workbook", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        export_roster(r.roster, r.report, tmp_path / "o.xlsx", soft_gap_ack=True)
    assert list(tmp_path.iterdir()) == []


def test_export_blocked_for_invalid_roster_and_unacknowledged_gaps(tmp_path):
    r = gen(make_emps(2), 2026, 12)  # soft gaps exist
    assert r.report.soft_gaps
    with pytest.raises(ExportRefused, match="acknowledge"):
        export_roster(r.roster, r.report, tmp_path / "a.xlsx")
    from dataclasses import replace
    bad_report = replace(r.report)
    bad_report.issues = list(r.report.issues)
    from shiftsync.scheduling.diagnostics import Issue, Severity
    bad_report.issues.append(Issue(Severity.ERROR, "X", "broken"))
    with pytest.raises(ExportRefused, match="hard validation"):
        export_roster(r.roster, bad_report, tmp_path / "b.xlsx", soft_gap_ack=True)
    assert not (tmp_path / "b.xlsx").exists()


def test_diagnostic_and_error_exports_are_not_rosters(tmp_path):
    from shiftsync.scheduling.diagnostics import Diagnostic, Severity
    p = export_diagnostics(tmp_path / "diag.xlsx", 2026, 12, [Diagnostic(Severity.ERROR, "X", "msg", "fix")], None)
    wb = load_workbook(p)
    assert wb.sheetnames == ["Diagnostics"] and "NOT A ROSTER" in wb["Diagnostics"]["A1"].value
    from shiftsync.excel.reader import RowIssue
    q = export_import_errors(tmp_path / "err.xlsx", [RowIssue("Employees", 4, "Team", "ERROR", "Team is required.")])
    assert load_workbook(q)["Import Errors"]["B2"].value == 4


def test_reupload_generated_workbook_for_next_month_continues_rotation(tmp_path):
    emps = make_emps(8) + make_emps(4, "Beta", "Pune", prefix="B")
    dec = gen(emps, 2026, 12)
    path = export(dec, tmp_path)
    imp = import_workbook(path)
    assert imp.can_schedule and len(imp.employees) == 12 and len(imp.history) == 12 and imp.meta["generatedfor"] == "2026-12"
    jan = gen(imp.employees, 2027, 1, imp.policy.with_(weekend_policy=dec.roster.policy.weekend_policy,
                                                      acknowledge_roster_date_carryover=True),
              imp.coverage, imp.history)
    assert jan.roster.solver.strategy == "ROUND_ROBIN"
    for e in emps:
        a, b = analytics.observed_week_shifts(dec.roster, e.employee_id), analytics.observed_week_shifts(jan.roster, e.employee_id)
        last, first = max(a), min(b)
        assert first == last and a[last] == b[first]  # 28 Dec week continues into January unchanged


def test_history_counts_never_double_count_partial_weeks(tmp_path):
    emps = make_emps(6)
    dec = gen(emps, 2026, 12)
    imp = import_workbook(export(dec, tmp_path, "dec.xlsx"))
    jan = gen(imp.employees, 2027, 1, roster_date_policy(), imp.coverage, imp.history)
    imp2 = import_workbook(export(jan, tmp_path, "jan.xlsx"))
    mondays = set()
    for r in (dec, jan):
        mondays |= {w.monday for w in r.roster.info.weeks}
    for rec in imp2.history.records.values():
        assert sum(rec.counts) == len(mondays)  # every Monday-week counted exactly once across both months
    # and without prior history the first export counts only that month's weeks
    for rec in imp.history.records.values():
        assert sum(rec.counts) == len(dec.roster.info.weeks)


def test_leave_and_inactive_reconcile_in_export(tmp_path):
    from dataclasses import replace
    emps = make_emps(5)
    emps[1] = replace(emps[1], leave_dates=frozenset({date(2026, 12, 8)}))
    r = gen(emps, 2026, 12)
    ws = load_workbook(export(r, tmp_path))["Roster"]
    row = [c.value for c in ws[3]]
    assert row[4 + 7] == "LV" and row[4 + 31 + 5] == 1  # 'Other' total
    assert row[4 + 31 + 3] + row[4 + 31 + 4] + row[4 + 31 + 5] == 31


def test_no_workforce_files_left_behind(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    r = gen(make_emps(5), 2026, 12)
    export(r, tmp_path / ".." / tmp_path.name)  # explicit destination only
    names = {p.name for p in tmp_path.iterdir()}
    assert not any(n.endswith((".db", ".sqlite", ".sqlite3", ".json", ".csv", ".pkl", ".cache")) for n in names)
    assert names == {default_filename(r.roster)}


def test_solver_roster_exports_too(tmp_path):
    cov = CoverageTable((CoverageRule("Alpha", None, target=(2, 2, 2), minimum=(1, 1, 1)),))
    r = gen(make_emps(6), 2026, 12, roster_date_policy(strategy=Strategy.CP_SAT), cov)
    wb = load_workbook(export(r, tmp_path))
    cov_rows = list(wb["Coverage"].iter_rows(min_row=2, values_only=True))
    assert cov_rows and cov_rows[0][0] == "Alpha" and cov_rows[0][4:7] == (2, 2, 2)
    assert os.path.getsize(tmp_path / default_filename(r.roster)) > 5000


def test_roster_sheet_has_hours_column_including_saturday_half_hour(tmp_path):
    from openpyxl import load_workbook as _lw

    from shiftsync.services import analytics as _an
    emps = make_emps(6)
    res = generate_roster(GenerateRequest(emps, 2026, 12, roster_date_policy(max_weekly_hours=48.0),
                                          CoverageTable(), RotationHistory()))
    out = export_roster(res.roster, res.report, tmp_path / "h.xlsx", soft_gap_ack=True)
    ws = _lw(out)["Roster"]
    hdr = [c.value for c in ws[1]]
    assert hdr[-1] == "Hours"
    first = [c.value for c in ws[2]]
    t = _an.employee_totals(res.roster, first[0])
    assert abs(first[-1] - t.hours) < 1e-9 and t.hours == t.workdays * 9.25
