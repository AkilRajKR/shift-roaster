"""v3.1: roster lifecycle at session level - save states, history, regenerate, next month, report refresh."""
from __future__ import annotations

from datetime import date

import pytest
from openpyxl import load_workbook

from shiftsync.domain.policies import CoverageRule, CoverageTable, RotationHistory
from shiftsync.excel.reader import ImportResult
from shiftsync.services.export import export_monthly
from shiftsync.services.generate import generate_roster
from shiftsync.services.history_store import HistoryStore
from shiftsync.services.report import ReportFilter
from shiftsync.services.session import HistoryConflict, Session, default_policy
from tests.conftest import make_emps


def make_session(tmp_path, y=2026, m=12, n=8) -> Session:
    s = Session(store=HistoryStore(tmp_path / "hist"))
    emps = make_emps(n, "Alpha") + make_emps(n, "Beta", "Pune")
    cov = CoverageTable((CoverageRule("Alpha", target=(2, 3, 2)),))
    s.imported = ImportResult(emps, [], cov, RotationHistory(), None, False, {}, "x", "people.xlsx")
    s.set_month(y, m)
    s.policy = default_policy()
    return s


def generate(s: Session):
    res = generate_roster(s.build_request())
    assert res.ok
    s.attach_result(res)
    return res


def test_dashboard_states_follow_the_workflow(tmp_path):
    s = Session(store=HistoryStore(tmp_path / "h"))
    assert s.roster_state == "none" and s.save_state == ""
    s = make_session(tmp_path)
    assert s.roster_state == "imported"
    generate(s)
    assert s.roster_state == "generated" and s.save_state == "Unsaved" and s.has_unsaved_roster


def test_save_state_unsaved_saved_modified_and_back_through_undo(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    meta = s.save_to_history()
    assert meta.employee_count == 16 and s.save_state == "Saved" and not s.has_unsaved_roster
    e = s.roster.employees[1]
    d = next(x for x in s.roster.dates if x.weekday() < 5 and s.roster.code(e.employee_id, x) in ("S1", "S2", "S3"))
    cand, _ = s.apply_leave({e.employee_id}, {d})
    assert cand is not None
    assert s.save_state == "Modified" and s.has_unsaved_roster
    assert s.undo() and s.save_state == "Saved"
    s.redo()
    s.save_to_history()
    assert s.save_state == "Saved" and len(s.store.archived(2026, 12)) == 1  # the earlier record was archived


def test_different_saved_roster_for_the_month_needs_confirmation(tmp_path):
    a = make_session(tmp_path)
    generate(a)
    a.save_to_history()
    b = make_session(tmp_path, n=6)  # a fresh session (different employees), same month
    b.store = a.store
    generate(b)
    with pytest.raises(HistoryConflict) as ex:
        b.save_to_history()
    assert ex.value.meta.employee_count == 16
    assert a.store.load(2026, 12).roster.employees == a.roster.employees  # nothing was overwritten
    b.save_to_history(replace_existing=True)
    assert a.store.load(2026, 12).meta.employee_count == 12
    assert len(a.store.archived(2026, 12)) == 1  # the replaced record is still recoverable


def test_open_previous_roster_review_edit_export(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    s.save_to_history()
    orig = s.roster
    t = Session(store=s.store)
    rep = t.open_from_history(2026, 12)
    assert rep.ok and t.roster_state == "historical" and t.save_state == "Saved" and not t.has_unsaved_roster
    assert dict(t.roster.codes) == dict(orig.codes) and (t.year, t.month) == (2026, 12)
    e = t.roster.employees[0]
    d = next(x for x in t.roster.dates if x.weekday() < 5 and t.roster.code(e.employee_id, x) in ("S1", "S2", "S3"))
    cand, _ = t.apply_leave({e.employee_id}, {d})
    assert cand is not None and t.save_state == "Modified"
    assert t.monthly_report() is not None
    out = export_monthly("complete", t.roster, t.result.report, tmp_path / "o.xlsx", soft_gap_ack=True)
    assert load_workbook(out).sheetnames[1] == "Employee Roster"


def test_report_refreshes_after_every_change_and_only_changed_employees_are_recomputed(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    r0 = s.monthly_report()
    assert r0 is s.monthly_report()  # cached while nothing changes
    e = s.roster.employees[2]
    d = next(x for x in s.roster.dates if x.weekday() < 5 and s.roster.code(e.employee_id, x) in ("S1", "S2", "S3"))
    misses = s._memo.misses
    s.apply_leave({e.employee_id}, {d})
    r1 = s.monthly_report()
    assert r1 is not r0 and s._memo.misses - misses == 1
    row = [x for x in r1.table("employees").rows if x[0] == e.employee_id][0]
    assert row[8] == 1
    assert dict(r1.summary)["Scheduling exceptions"] is not None
    s.undo()
    assert [x for x in s.monthly_report().table("employees").rows if x[0] == e.employee_id][0][8] == 0


def test_regenerate_keeps_valid_manual_approvals_and_undo_restores_previous(tmp_path):
    from shiftsync.services.ops import apply_changes
    s = make_session(tmp_path)
    generate(s)
    r = s.roster
    e = r.employees[3]
    wk = r.info.weeks[2].monday
    done = False
    from shiftsync.domain.shift import Shift
    for sh in (Shift.S1, Shift.S2, Shift.S3):
        cand, rep = apply_changes(r, [(e.employee_id, wk, sh)], "approved")
        if cand is not None and cand.week_shifts[e.employee_id][wk] != r.week_shifts[e.employee_id][wk]:
            s.replace_roster(cand, rep)
            done = True
            break
    assert done
    before = s.roster
    assert before.overrides
    generate(s)  # Regenerate Current Month
    assert s.roster.overrides and s.roster.overrides[0].employee_id == e.employee_id  # approval survived
    assert s.undo() and s.roster is before  # Undo brings the previous roster back


def test_next_month_continues_rotation_and_comparison_appears(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    s.save_to_history()
    plan = s.next_month_plan()
    assert (plan["year"], plan["month"]) == (2027, 1) and plan["continues"]
    generate(s)
    rep = s.monthly_report()
    assert rep.has_comparison and rep.section("comparison") is not None
    cont = {r[0]: r[2] for r in rep.table("comparison").rows if r[0].startswith("Rotation continuity")}
    assert sum(cont.values()) == 16 and cont["Rotation continuity – repeated last shift"] == 0


def test_plan_other_month_uses_saved_history_or_says_fresh(tmp_path):
    s = make_session(tmp_path, m=11)
    generate(s)
    s.save_to_history()
    plan = s.plan_month(2027, 3)  # a gap: no February roster
    assert not plan["continues"] and "fresh" in plan["continuity"]
    t = make_session(tmp_path, m=12)
    t.store = s.store
    generate(t)
    plan = t.plan_month(2027, 1)
    assert plan["continues"]
    u = Session(store=s.store)
    u.open_from_history(2026, 11)
    plan = u.plan_month(2026, 12)  # December from a saved November
    assert plan["continues"] and "November 2026" in plan["continuity"]


def test_report_filter_through_session(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    R = s.monthly_report(ReportFilter(team="Beta"))
    assert dict(R.summary)["Total employees"] == "8"


def test_full_lifecycle(tmp_path):
    """import -> generate -> edit -> report -> export -> next month -> generate -> comparison -> export."""
    s = make_session(tmp_path)
    assert s.roster_state == "imported"
    generate(s)
    e = s.roster.employees[0]
    d = next(x for x in s.roster.dates if x.weekday() < 5 and s.roster.code(e.employee_id, x) in ("S1", "S2", "S3"))
    s.apply_leave({e.employee_id}, {d})
    assert dict(s.monthly_report().summary)["Total employees"] == "16"
    out = export_monthly("complete", s.roster, s.result.report, tmp_path / "dec.xlsx", soft_gap_ack=True)
    s.mark_saved(out)
    s.save_to_history()
    assert s.save_state == "Saved"
    s.next_month_plan()
    assert s.roster_state == "imported"
    generate(s)
    assert s.roster.info.month == 1 and s.monthly_report().has_comparison
    out2 = export_monthly("report", s.roster, s.result.report, tmp_path / "jan.xlsx", prev=s.previous_roster())
    wb = load_workbook(out2)
    text = " ".join(str(c.value) for row in wb["Monthly Summary"].iter_rows() for c in row if c.value is not None)
    assert "vs December 2026" in text
    # leave from December was not carried into January
    assert all(not x.leave_dates or min(x.leave_dates) >= date(2027, 1, 1) for x in s.imported.employees)


def test_previous_month_is_read_from_disk_once_not_after_every_edit(tmp_path, monkeypatch):
    a = make_session(tmp_path, m=11)
    generate(a)
    a.save_to_history()
    b = make_session(tmp_path, m=12)
    b.store = a.store
    generate(b)
    calls = []
    real = b.store.previous
    monkeypatch.setattr(b.store, "previous", lambda y, m: (calls.append((y, m)), real(y, m))[1])
    assert b.monthly_report().has_comparison
    e = b.roster.employees[0]
    for d in [x for x in b.roster.dates if x.weekday() < 5 and b.roster.code(e.employee_id, x) in ("S1", "S2", "S3")][:3]:
        b.apply_leave({e.employee_id}, {d})
        assert b.monthly_report().has_comparison
    assert len(calls) == 1
    b.save_to_history()  # saved months changed: the cache is dropped
    b.monthly_report()
    assert len(calls) == 2
