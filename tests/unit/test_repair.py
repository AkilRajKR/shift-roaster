"""One-click import repair ("Fix all & Generate"): duplicates merged or renumbered, nothing dropped silently."""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

from shiftsync.excel.reader import import_workbook
from shiftsync.services import insights
from shiftsync.services.repair import fix_import

DATA = Path(__file__).resolve().parents[1] / "data" / "expanded_with_duplicates.xlsx"


def book(tmp_path, rows):
    wb = Workbook()
    ws = wb.active
    ws.title = "Employees"
    ws.append(["Team Name", "Employee Name", "Employee ID", "Location", "Phone Number"])
    for r in rows:
        ws.append(r)
    p = tmp_path / "w.xlsx"
    wb.save(p)
    return p


def test_identical_repeat_is_merged_and_conflicting_id_is_renumbered(tmp_path):
    imp = import_workbook(book(tmp_path, [
        ["Pay", "Asha K", "E1", "Pune", ""], ["Pay", "Asha K", "E1", "Pune", ""],      # same person twice
        ["Pay", "Ravi S", "E2", "Pune", ""], ["Pay", "Mohan T", "E2", "Pune", ""],     # two people, one ID
        ["Pay", "Leela N", "E3", "Pune", ""]]))
    assert not imp.can_schedule and imp.fixable and len(imp.errors) == 2
    fixed, rep = fix_import(imp)
    assert (rep.merged, rep.renumbered, rep.set_aside) == (1, 1, 0)
    assert fixed.can_schedule and not fixed.errors and len(fixed.employees) == 4
    by_name = {e.name: e.employee_id for e in fixed.employees}
    assert by_name["Ravi S"] == "E2" and by_name["Mohan T"] == "E2-2"  # first row keeps the ID; nobody is dropped
    assert len({e.employee_id for e in fixed.employees}) == 4
    assert len(imp.employees) == 3 and len(imp.errors) == 2  # the original result is untouched
    assert len(fixed.fixes) == 2 and all("Fixed." in i.message for i in fixed.issues if i.severity == "WARNING" and "uplicate" in i.message)


def test_new_id_never_collides_with_an_existing_one(tmp_path):
    imp = import_workbook(book(tmp_path, [
        ["Pay", "A", "E2", "Pune", ""], ["Pay", "B", "E2", "Pune", ""], ["Pay", "C", "E2", "Pune", ""],
        ["Pay", "D", "E2-2", "Pune", ""]]))
    fixed, rep = fix_import(imp)
    ids = [e.employee_id for e in fixed.employees]
    assert len(ids) == 4 == len(set(ids)) and rep.renumbered == 2


def test_unfixable_rows_are_set_aside_and_listed_not_silently_dropped(tmp_path):
    imp = import_workbook(book(tmp_path, [["Pay", "A", "E1", "Pune", ""], ["Pay", "", "E2", "Pune", ""]]))
    assert imp.errors and imp.fixable
    fixed, rep = fix_import(imp)
    assert rep.set_aside == 1 and fixed.can_schedule and len(fixed.employees) == 1
    assert any(i.message.startswith("Set aside") and i.row == 3 for i in fixed.issues)
    sm = insights.import_summary(fixed)
    assert sm.invalid == 1 and sm.valid == 1  # the set-aside row still counts as invalid in the summary
    assert "not scheduled" in insights.advice_for("Set aside (not scheduled): x") or "not scheduled" in insights.validation_rows(fixed)[-1]["fix"]


def test_file_level_problems_are_not_pretended_fixed(tmp_path):
    p = tmp_path / "empty.xlsx"
    wb = Workbook()
    wb.active.title = "Employees"
    wb.active.append(["nothing", "useful"])
    wb.save(p)
    imp = import_workbook(p)
    fixed, rep = fix_import(imp)
    assert not fixed.can_schedule and not rep.changed


def test_clean_workbook_is_unchanged(tmp_path):
    imp = import_workbook(book(tmp_path, [["Pay", "A", "E1", "Pune", ""]]))
    assert not imp.fixable
    fixed, rep = fix_import(imp)
    assert not rep.changed and rep.sentence() == "Nothing needed fixing." and len(fixed.employees) == 1


def test_expanded_dummy_workbook_regression():
    """The reported workbook: 169 rows, 11 repeated IDs (8 identical rows + 3 different people)."""
    imp = import_workbook(DATA)
    assert len(imp.employees) == 158 and len(imp.errors) == 11 and not imp.can_schedule
    fixed, rep = fix_import(imp)
    assert (rep.merged, rep.renumbered, rep.set_aside) == (8, 3, 0)
    assert len(fixed.employees) == 161 and fixed.can_schedule and not fixed.errors
    assert len({e.employee_id for e in fixed.employees}) == 161
    assert {e.name for e in fixed.employees} >= {"Dummy Conflict 2", "Dummy Conflict 3", "Pla Person 4"}  # nobody lost
    sm = insights.import_summary(fixed)
    assert (sm.total_records, sm.valid, sm.invalid, sm.duplicates) == (169, 161, 0, 11)
