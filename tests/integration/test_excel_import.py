from __future__ import annotations

import zipfile
from datetime import date

import pytest
from openpyxl import Workbook

from shiftsync.domain.shift import Shift
from shiftsync.excel.reader import (
    ImportOptions,
    default_options,
    import_workbook,
    inspect_workbook,
)
from shiftsync.excel.safety import UnsafeWorkbookError, check_workbook_file, safe_sheet_name
from shiftsync.excel.template import write_template


def save(wb, tmp_path, name="in.xlsx"):
    p = tmp_path / name
    wb.save(p)
    return p


def simple_wb(rows, headers=("Employee ID", "Employee Name", "Team", "Location"), title="Employees"):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws.append(list(headers))
    for r in rows:
        ws.append(r)
    return wb


def test_template_imports_cleanly(tmp_path):
    p = write_template(tmp_path / "t.xlsx")
    r = import_workbook(p)
    assert r.can_schedule and not r.errors
    assert len(r.employees) == 28 and len(r.teams) == 4 and len(r.locations) == 3
    assert r.coverage.rules and r.control_sheets["policy"] == "Policy"
    assert r.policy is not None and r.policy.weekend_policy is None  # policy must still be chosen by the user


def test_minimum_columns_name_and_team_only(tmp_path):
    p = save(simple_wb([["Ananya R", "Automation"], ["Ravi K", "Automation"]], headers=("Employee Name", "Team")), tmp_path)
    r = import_workbook(p)
    assert r.can_schedule and len(r.employees) == 2
    assert all(e.id_generated and e.employee_id.startswith("AUTO-") for e in r.employees)
    assert all(e.location == "Default" for e in r.employees)
    assert any("no Employee ID" in w.message for w in r.warnings)


def test_capitalisation_and_header_synonyms(tmp_path):
    p = save(simple_wb([["E1", "Ana", "Dev", "Chennai"]], headers=("EMP ID", "full name", "DEPARTMENT", "city")), tmp_path)
    r = import_workbook(p)
    assert r.can_schedule and r.employees[0].team == "Dev" and r.employees[0].location == "Chennai"


def test_leading_zero_ids_preserved_text_and_numeric_format(tmp_path):
    wb = simple_wb([["00123", "A", "T", "L"], [45, "B", "T", "L"]])
    wb.active["A3"].number_format = "00000"
    r = import_workbook(save(wb, tmp_path))
    assert [e.employee_id for e in r.employees] == ["00123", "00045"]


def test_duplicate_ids_are_errors_never_merged(tmp_path):
    wb = simple_wb([["E1", "A", "T", "L"], ["E1", "B", "T", "L"], ["E2", "A", "T", "L"]])
    r = import_workbook(save(wb, tmp_path))
    assert not r.can_schedule
    err = r.errors[0]
    assert err.sheet == "Employees" and err.row == 3 and "Duplicate" in err.message


def test_same_name_without_ids_stay_separate_people(tmp_path):
    wb = simple_wb([[None, "Ravi K", "T", "L"], [None, "Ravi K", "T", "L"]])
    r = import_workbook(save(wb, tmp_path))
    ids = [e.employee_id for e in r.employees]
    assert len(set(ids)) == 2 and r.can_schedule
    assert any("SEPARATE person" in w.message for w in r.warnings)


def test_generated_ids_are_deterministic(tmp_path):
    wb1 = simple_wb([[None, "Ravi K", "T", "L"]])
    wb2 = simple_wb([[None, "ravi  k", "t", "l"]])
    a = import_workbook(save(wb1, tmp_path, "a.xlsx")).employees[0].employee_id
    b = import_workbook(save(wb2, tmp_path, "b.xlsx")).employees[0].employee_id
    assert a == b


def test_missing_required_values_have_row_numbers(tmp_path):
    wb = simple_wb([["E1", "A", "T", "L"], ["E2", "", "T", "L"], ["E3", "C", "", "L"]])
    r = import_workbook(save(wb, tmp_path))
    assert not r.can_schedule
    rows = {(e.row, e.column) for e in r.errors}
    assert (3, "Employee Name") in rows and (4, "Team") in rows


def test_missing_name_column_is_not_detected_as_employee_sheet(tmp_path):
    wb = simple_wb([["E1", "T"]], headers=("Employee ID", "Team"))
    insp = inspect_workbook(save(wb, tmp_path))
    assert insp.layout == "none" and any("No employee sheet" in w for w in insp.warnings)


def test_team_name_variants_merge_with_visible_warning(tmp_path):
    wb = simple_wb([["E1", "A", "Automation", "L"], ["E2", "B", "automation ", "L"], ["E3", "C", "AUTOMATION", "L"]])
    r = import_workbook(save(wb, tmp_path))
    assert len(r.teams) == 1 and r.team_variants
    assert any("Spelling variants" in w.message for w in r.warnings)


def test_separate_sheets_per_team_infer_team_from_sheet_name(tmp_path):
    wb = Workbook()
    for team, n in (("Automation", 3), ("Development", 4)):
        ws = wb.create_sheet(team)
        ws.append(["Employee ID", "Employee Name", "Location"])
        for i in range(n):
            ws.append([f"{team[:2]}{i}", f"P{i}", "Chennai"])
    wb.remove(wb["Sheet"])
    wb.create_sheet("Coverage").append(["Team", "S1 Target"])
    p = save(wb, tmp_path)
    insp = inspect_workbook(p)
    assert insp.layout == "per_team" and set(insp.selected) == {"Automation", "Development"}
    assert all(s.team_from_sheet_name for s in insp.sheets if s.kind == "employees")
    r = import_workbook(p)
    assert len(r.employees) == 7 and r.teams == ["Automation", "Development"]


def test_grouped_layout_blank_team_cells_fill_down_only_when_enabled(tmp_path):
    wb = simple_wb([["E1", "A", "Auto", "L"], ["E2", "B", None, "L"], ["E3", "C", "Dev", "L"], ["E4", "D", None, "L"]])
    p = save(wb, tmp_path)
    r = import_workbook(p)
    assert not r.can_schedule  # blank team cells are never silently inferred
    insp = inspect_workbook(p)
    opts = default_options(insp)
    opts.fill_down_team = True
    r2 = import_workbook(p, opts)
    assert r2.can_schedule and [e.team for e in r2.employees] == ["Auto", "Auto", "Dev", "Dev"]


def test_grouped_layout_team_heading_rows(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Employees"
    ws.append(["Employee ID", "Employee Name", "Location"])
    ws.append(["Automation"])
    ws.append(["E1", "A", "L"])
    ws.append(["E2", "B", "L"])
    ws.append(["Development"])
    ws.append(["E3", "C", "L"])
    p = save(wb, tmp_path)
    opts = default_options(inspect_workbook(p))
    opts.team_header_rows = True
    r = import_workbook(p, opts)
    assert r.can_schedule and [e.team for e in r.employees] == ["Automation", "Automation", "Development"]


def test_custom_column_mapping(tmp_path):
    wb = simple_wb([["x", "Who", "Grp", "Spot"]], headers=("Code", "Person", "Crew", "Site2"))
    p = save(wb, tmp_path)
    insp = inspect_workbook(p)
    assert insp.layout == "none"
    opts = ImportOptions(sheets=["Employees"], mappings={"Employees": {"id": 0, "name": 1, "team": 2, "location": 3}},
                         header_rows={"Employees": 1})
    r = import_workbook(p, opts)
    assert r.can_schedule and r.employees[0].team == "Grp" and r.employees[0].employee_id == "x"


def test_formula_cells_are_never_trusted(tmp_path):
    wb = simple_wb([["E1", "=1+1", "T", "L"], ["E2", "B", "T", "L"]])
    wb.active["C3"] = "=A1"
    r = import_workbook(save(wb, tmp_path))
    assert not r.can_schedule
    assert any("formula" in e.message.lower() or "rejected" in e.message for e in r.errors)
    assert not any(e.name == "=1+1" for e in r.employees)


def test_optional_fields_parse(tmp_path):
    wb = simple_wb([["E1", "A", "T", "L", "S1, S3", "S3", date(2026, 12, 14), None, "Yes", "2026-12-07, 2026-12-21..2026-12-23"],
                    ["E2", "B", "T", "L", None, None, None, None, "No", None]],
                   headers=("Employee ID", "Employee Name", "Team", "Location", "Allowed Shifts", "Fixed Shift",
                            "Start Date", "End Date", "Active", "Leave Dates"))
    r = import_workbook(save(wb, tmp_path))
    a, b = r.employees
    assert a.allowed_shifts == frozenset({Shift.S1, Shift.S3}) and a.fixed_shift == Shift.S3
    assert a.start_date == date(2026, 12, 14)
    assert a.leave_dates == {date(2026, 12, 7), date(2026, 12, 21), date(2026, 12, 22), date(2026, 12, 23)}
    assert b.active is False


def test_bad_optional_values_are_row_errors(tmp_path):
    wb = simple_wb([["E1", "A", "T", "L", "S9"]], headers=("Employee ID", "Employee Name", "Team", "Location", "Allowed Shifts"))
    r = import_workbook(save(wb, tmp_path))
    assert not r.can_schedule and r.errors[0].column == "Allowed Shifts"


def test_coverage_validation(tmp_path):
    wb = simple_wb([["E1", "A", "T", "L"]])
    cov = wb.create_sheet("Coverage")
    cov.append(["Team", "Location", "Week Start", "S1 Target", "S1 Min", "S1 Max"])
    cov.append(["T", "L", None, 3, 1, 5])
    cov.append(["T", "L", None, 1, 2, 5])      # min > target
    cov.append(["T", "L", None, -1, None, None])  # negative
    cov.append(["T", "L", date(2026, 12, 2), 1, None, None])  # not a Monday
    cov.append(["Ghost", "L", None, 1, None, None])
    r = import_workbook(save(wb, tmp_path))
    assert len(r.coverage.rules) == 2
    msgs = " | ".join(e.message for e in r.errors)
    assert "minimum 2 is greater than target 1" in msgs and "non-negative" in msgs and "not a Monday" in msgs
    assert any("unknown team" in w.message for w in r.warnings)


def test_history_and_availability_sheets(tmp_path):
    wb = simple_wb([["E1", "A", "T", "L"], ["E2", "B", "T", "L"]])
    h = wb.create_sheet("Rotation History")
    h.append(["Employee ID", "Previous Week Start", "Previous Shift", "S1 Count", "S2 Count", "S3 Count", "Last Shift End"])
    h.append(["E1", date(2026, 11, 30), "S2", 3, 2, 1, "2026-12-01 00:30"])
    h.append(["E1", date(2026, 11, 23), "S1", 1, 1, 1, None])
    h.append(["E2", date(2026, 12, 2), "S1", 0, 0, 0, None])  # not a Monday
    h.append(["E1", date(2026, 11, 30), "S3", 0, 0, 0, None])  # conflicting duplicate
    av = wb.create_sheet("Availability")
    av.append(["Employee ID", "Start Date", "End Date", "Status"])
    av.append(["E2", date(2026, 12, 7), date(2026, 12, 8), "Approved Leave"])
    av.append(["E2", date(2026, 12, 14), None, "Pending"])
    av.append(["E9", date(2026, 12, 14), None, "Leave"])
    r = import_workbook(save(wb, tmp_path))
    rec = r.history.get("E1")
    assert rec.shift == Shift.S2 and rec.counts == (3, 2, 1) and rec.last_end.hour == 0 and rec.last_end.minute == 30
    assert any("not a Monday" in e.message for e in r.errors)
    assert any("Conflicting history" in e.message for e in r.errors)
    assert r.employees[1].leave_dates == {date(2026, 12, 7), date(2026, 12, 8)}
    assert sum("Not approved" in w.message for w in r.warnings) == 1
    assert any("Unknown employee" in w.message for w in r.warnings)


def test_policy_sheet_loaded_but_ack_never_loaded(tmp_path):
    wb = simple_wb([["E1", "A", "T", "L"]])
    p = wb.create_sheet("Policy")
    p.append(["Key", "Value"])
    for kv in (("weekend_policy", "ROSTER_DATE"), ("acknowledge_roster_date_carryover", "Yes"),
               ("rotation_mode", "STRICT_CYCLE"), ("overflow_shift", "S2"), ("min_rest_hours", "12")):
        p.append(list(kv))
    r = import_workbook(save(wb, tmp_path))
    assert r.policy.weekend_policy.value == "ROSTER_DATE" and r.policy.overflow_shift == Shift.S2
    assert r.policy.rotation_mode.value == "STRICT_CYCLE" and r.policy.min_rest_hours == 12
    assert r.policy.acknowledge_roster_date_carryover is False


# ----------------------------------------------------------------- safety
def test_rejects_non_xlsx_and_garbage(tmp_path):
    for name, data in (("a.csv", b"a,b"), ("a.xls", b"x"), ("empty.xlsx", b""), ("bad.xlsx", b"not a zip")):
        p = tmp_path / name
        p.write_bytes(data)
        with pytest.raises(UnsafeWorkbookError):
            check_workbook_file(p)
    with pytest.raises(UnsafeWorkbookError):
        check_workbook_file(tmp_path / "missing.xlsx")


def test_rejects_macros_external_links_and_entities(tmp_path):
    good = write_template(tmp_path / "ok.xlsx")
    def clone(extra_name, data, name):
        out = tmp_path / name
        with zipfile.ZipFile(good) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for it in zin.infolist():
                zout.writestr(it, zin.read(it))
            zout.writestr(extra_name, data)
        return out
    for name, entry in (("macro.xlsx", "xl/vbaProject.bin"), ("ext.xlsx", "xl/externalLinks/externalLink1.xml")):
        with pytest.raises(UnsafeWorkbookError):
            check_workbook_file(clone(entry, b"x", name))
    with pytest.raises(UnsafeWorkbookError):
        check_workbook_file(clone("xl/evil.xml", b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x/>', "xxe.xlsx"))
    with pytest.raises(UnsafeWorkbookError):
        check_workbook_file(clone("../escape.txt", b"x", "slip.xlsx"))


def test_zip_size_limits(tmp_path):
    from shiftsync.excel.safety import Limits
    good = write_template(tmp_path / "ok.xlsx")
    with pytest.raises(UnsafeWorkbookError):
        check_workbook_file(good, Limits(max_compressed_bytes=1000))
    with pytest.raises(UnsafeWorkbookError):
        check_workbook_file(good, Limits(max_uncompressed_bytes=1000))
    with pytest.raises(UnsafeWorkbookError):
        check_workbook_file(good, Limits(max_entries=3))


def test_row_limit_enforced(tmp_path):
    from shiftsync.excel.safety import Limits
    wb = simple_wb([[f"E{i}", "A", "T", "L"] for i in range(50)])
    p = save(wb, tmp_path)
    with pytest.raises(UnsafeWorkbookError):
        import_workbook(p, ImportOptions(limits=Limits(max_rows=20)))


def test_safe_sheet_names_unique():
    used: set[str] = set()
    a = safe_sheet_name("Team: A/B?", used)
    b = safe_sheet_name("Team: A/B?", used)
    assert a != b and len(b) <= 31 and not any(c in a + b for c in "[]:*?/\\")


def test_phone_number_column_is_imported_as_text(tmp_path):
    p = tmp_path / "ph.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Employees"
    ws.append(["Team Name", "Employee Name", "Employee ID", "Location", "Phone Number"])
    ws.append(["Alpha", "Asha", "A1", "Chennai", "+91 98765 43210"])
    ws.append(["Alpha", "Ben", "A2", "Chennai", 9876543210])
    ws.append(["Beta", "Cara", "B1", "Pune", "09876 543210"])
    wb.save(p)
    res = import_workbook(p)
    assert not res.errors
    got = {e.employee_id: e.phone for e in res.employees}
    assert got == {"A1": "+91 98765 43210", "A2": "9876543210", "B1": "09876 543210"}
    assert sorted(res.teams) == ["Alpha", "Beta"]
