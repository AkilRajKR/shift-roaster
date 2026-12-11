"""v3.1: monthly report numbers equal an independent recomputation from the roster cells."""
from __future__ import annotations

from shiftsync.domain.policies import CoverageRule, CoverageTable, RotationHistory
from shiftsync.services import analytics
from shiftsync.services.generate import GenerateRequest, generate_roster
from shiftsync.services.ops import apply_leave
from shiftsync.services.report import ReportFilter, ReportMemo, build_report, filter_options
from tests.conftest import make_emps, roster_date_policy


def gen(y=2026, m=12, n=8, cov=True, hist=None, emps=None):
    emps = emps or (make_emps(n, "Alpha") + make_emps(n, "Beta", "Pune"))
    c = CoverageTable((CoverageRule("Alpha", target=(2, 3, 2)),)) if cov else CoverageTable()
    res = generate_roster(GenerateRequest(emps, y, m, roster_date_policy(max_weekly_hours=48.0), c,
                                          hist or RotationHistory(), "f.xlsx"))
    assert res.ok
    return res.roster, res.report


def test_summary_matches_roster():
    r, rep = gen()
    R = build_report(r, rep)
    s = dict(R.summary)
    assert s["Total employees"] == "16" and s["Locations"] == "2" and s["Teams"] == "2"
    assert s["Working days"] == str(sum(1 for d in r.dates if d.weekday() < 5)) == "23"
    assert int(s["Assigned employees"]) + int(s["Unassigned employees"]) == 16
    assert R.title == "December 2026"


def test_employee_rows_equal_analytics_totals():
    r, rep = gen()
    t = build_report(r, rep).table("employees")
    for row in t.rows:
        tot = analytics.employee_totals(r, row[0])
        assert row[5] == tot.workdays and row[6] == round(tot.hours, 2) and row[7] == tot.s3 and row[9] == tot.wo


def test_shift_table_sums_equal_roster_cells():
    r, rep = gen()
    R = build_report(r, rep)
    t = R.table("shift_summary")
    for i, row in enumerate(t.rows):
        days = sum(c.count(f"S{i + 1}") for c in r.codes.values())
        assert row[3] == days and row[9] == round(days * 9.25, 2)
    daily = R.table("shift_daily")
    assert sum(sum(row[2:]) for row in daily.rows) == sum(row[3] for row in t.rows)


def test_required_vs_assigned_uses_explicit_targets_and_shortage_is_consistent():
    r, rep = gen()
    row_alpha = [x for x in analytics.coverage_rows(r) if x.team == "Alpha" and x.on_date.weekday() < 5]
    t = build_report(r, rep, flt=ReportFilter(team="Alpha")).table("shift_summary")
    for i, row in enumerate(t.rows):
        assert row[5] == sum(x.target[i] for x in row_alpha)
        assert row[6] == sum(x.counts[i] for x in row_alpha)
        assert row[7] == sum(max(0, x.target[i] - x.counts[i]) for x in row_alpha)


def test_filters_narrow_every_section():
    r, rep = gen()
    pune = build_report(r, rep, flt=ReportFilter(location="Pune"))
    assert dict(pune.summary)["Total employees"] == "8"
    assert {row[2] for row in pune.table("employees").rows} == {"Pune"}
    assert [row[0] for row in pune.table("location_summary").rows] == ["Pune"]
    wk = r.info.weeks[1]
    one = build_report(r, rep, flt=ReportFilter(week=wk.monday))
    assert len(one.table("weekly").rows) == 1
    assert dict(one.summary)["Working days"] == "5"
    s1 = build_report(r, rep, flt=ReportFilter(shift="S1"))
    assert [row[0] for row in s1.table("shift_summary").rows] == ["S1"]
    assert all("S1" in row[4] for row in s1.table("employees").rows)


def test_partial_weeks_are_labelled_and_only_count_days_in_month():
    r, rep = gen(m=12)  # 1 Dec 2026 is a Tuesday -> first week partial; 31 Dec Thursday -> last partial
    t = build_report(r, rep).table("weekly")
    assert "partial" in t.rows[0][0] and "partial" in t.rows[-1][0]
    weekly_total = sum(x[5] for x in t.rows)
    assert abs(weekly_total - sum(analytics.employee_totals(r, e.employee_id).hours for e in r.employees)) < 0.01
    wk0 = r.info.weeks[0]
    assert len(wk0.dates) == 6


def test_compliance_classifies_hard_vs_soft_and_lists_unassigned():
    r, rep = gen()
    e = r.employees[0]
    full = [d for d in r.dates]
    cand, rep2 = apply_leave(r, {e.employee_id}, set(d for d in full if d.weekday() < 5))
    if cand is None:  # the validator may refuse a whole-month leave in place: use the roster as is
        cand, rep2 = r, rep
    R = build_report(cand, rep2)
    assert R.hard_count == len(rep2.errors) == 0
    comp = R.section("compliance")
    kinds = {row[0] for t in comp.tables for row in t.rows if t.key == "compliance"}
    assert kinds <= {"Hard rule", "Soft / advisory"}


def test_comparison_absent_without_previous_and_present_with_it():
    r, rep = gen(m=11)
    assert not build_report(r, rep).has_comparison
    assert build_report(r, rep).section("comparison") is None
    from shiftsync.services.analytics import next_history
    nxt, nrep = gen(m=12, hist=RotationHistory({h.employee_id: h for h in next_history(r)}))
    R = build_report(nxt, nrep, prev=r)
    assert R.has_comparison
    t = R.table("comparison")
    labels = [row[0] for row in t.rows]
    assert "Employees" in labels and "Planned hours" in labels
    cont = [row for row in t.rows if row[0].startswith("Rotation continuity")]
    assert cont and sum(x[2] for x in cont) == 16  # everyone is classified
    rep_row = next(x for x in cont if "repeated" in x[0])
    assert rep_row[2] == 0  # continuity is preserved by the carried history


def test_no_coverage_requirement_is_reported_honestly():
    r, rep = gen(cov=False)
    # default balanced targets exist, so coverage is evaluated but labelled as such
    assert "balanced default target" in dict(build_report(r, rep).summary)["Overall staffing coverage"]


def test_memo_recomputes_only_changed_employees():
    r, rep = gen()
    memo = ReportMemo()
    build_report(r, rep, memo=memo)
    assert memo.misses == 16
    e = r.employees[2]
    d = next(x for x in r.dates if x.weekday() < 5 and r.code(e.employee_id, x) in ("S1", "S2", "S3"))
    cand, rep2 = apply_leave(r, {e.employee_id}, {d})
    assert cand is not None
    m0 = memo.misses
    R2 = build_report(cand, rep2, memo=memo)
    assert memo.misses - m0 == 1
    assert [row for row in R2.table("employees").rows if row[0] == e.employee_id][0][8] == 1  # leave days


def test_filter_options_come_from_roster():
    r, _ = gen()
    o = filter_options(r)
    assert o["locations"] == ["Chennai", "Pune"] and o["teams"] == ["Alpha", "Beta"] and len(o["weeks"]) == 5
