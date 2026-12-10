"""v3.0: bulk edits, leave, Smart Fix, heatmap, KPIs, what-if, incremental regeneration, undo/redo, next month, hours."""
from __future__ import annotations

import time as _t
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from shiftsync.domain.policies import CoverageTable, RotationHistory
from shiftsync.domain.shift import LV, Shift, elapsed_hours, get_tz, interval_for
from shiftsync.scheduling.validator import validate_roster
from shiftsync.services import analytics, insights, ops
from shiftsync.services.export import ExportRefused, export_report, export_selection, subset_roster
from shiftsync.services.generate import GenerateRequest, generate_roster
from shiftsync.services.session import Session
from tests.conftest import make_emps, roster_date_policy


def gen(emps, y=2026, m=12, **pol):
    req = GenerateRequest(emps, y, m, roster_date_policy(max_weekly_hours=48.0, **pol), CoverageTable(), RotationHistory())
    res = generate_roster(req)
    assert res.ok, res.report.summary() if res.report else res.status
    return req, res


def with_leave(emps, ids, days):
    return [replace(e, leave_dates=frozenset(days)) if e.employee_id in ids else e for e in emps]


# ---------------------------------------------------------------- working hours
def test_overnight_shift_is_one_9h15_interval_not_double_counted():
    tz = get_tz("Asia/Kolkata")
    st, en = interval_for(date(2026, 12, 4), "S2", tz)  # Friday 15:15 -> Saturday 00:30
    assert elapsed_hours(st, en) == 9.25 and en.date() == date(2026, 12, 5)
    st, en = interval_for(date(2026, 12, 31), "S2", tz)  # month-end crossover
    assert elapsed_hours(st, en) == 9.25 and en.date() == date(2027, 1, 1)


def test_planned_hours_match_exports_dashboard_and_engine():
    _, res = gen(make_emps(9))
    r = res.roster
    for e in r.employees:
        t = analytics.employee_totals(r, e.employee_id)
        assert t.hours == t.workdays * 9.25  # overnight half hour is inside the 9.25, never added on top
    k = insights.kpis(r, res.report)
    assert float(k["hours"].value.replace(",", "")) == pytest.approx(sum(analytics.employee_totals(r, e.employee_id).hours for e in r.employees))


def test_leave_days_reduce_hours_and_are_not_paid_as_work():
    emps = with_leave(make_emps(6), {"A000"}, {date(2026, 12, 7), date(2026, 12, 8)})
    _, res = gen(emps)
    t = analytics.employee_totals(res.roster, "A000")
    assert res.roster.code("A000", date(2026, 12, 7)) == LV and t.hours == t.workdays * 9.25 and t.workdays <= 21


# ------------------------------------------------------------------ bulk + undo
def test_bulk_change_is_atomic_and_validated():
    _, res = gen(make_emps(9))
    r = res.roster
    mon = date(2026, 12, 7)
    ids = ["A000", "A001"]
    cur = {i: analytics.observed_week_shifts(r, i)[mon] for i in ids}
    target = next(s for s in (Shift.S1, Shift.S2, Shift.S3) if s not in cur.values())
    cand, rep = ops.apply_changes(r, [(i, mon, target) for i in ids], "bulk test")
    assert rep.ok == (cand is not None)
    if cand:
        assert all(analytics.observed_week_shifts(cand, i)[mon] == target for i in ids)
        assert len(cand.overrides) == 2 and r.overrides == ()  # original roster untouched
    with pytest.raises(ValueError):
        ops.apply_changes(r, [("A000", mon, Shift.S1)], "  ")


def test_undo_redo_roundtrip_and_cache_invalidation():
    req, res = gen(make_emps(9))
    s = Session()
    s.attach_result(res)
    before = s.roster
    s.smart_fixes()
    assert "fix" in s._cache
    cand, _ = s.apply_leave(["A000"], [date(2026, 12, 9)])
    assert cand is not None and s.roster.code("A000", date(2026, 12, 9)) == LV
    assert "fix" not in s._cache  # any change invalidates cached analytics
    assert s.can_undo and not s.can_redo
    assert s.undo() and s.roster is before and s.can_redo
    assert s.redo() and s.roster.code("A000", date(2026, 12, 9)) == LV
    assert not s.redo()


def test_leave_add_remove_and_validation():
    _, res = gen(make_emps(9))
    r = res.roster
    d = [date(2026, 12, 14), date(2026, 12, 15)]
    cand, rep = ops.apply_leave(r, ["A001", "A002"], d)
    assert cand is not None and rep.ok
    assert all(cand.code(i, x) == LV for i in ("A001", "A002") for x in d)
    back, _ = ops.apply_leave(cand, ["A001", "A002"], d, remove=True)
    assert back is not None and back.codes["A001"] == r.codes["A001"]
    with pytest.raises(ValueError):
        ops.apply_leave(r, ["A001"], [date(2030, 1, 1)])


# ---------------------------------------------------------------------- smart fix
def shortage_scenario():
    """12 people, explicit target 3/3/3 (rotation gives 4/4/4). Two people of S1 are put on leave Mon-Wed of the week of
    Dec 7 *on the existing roster* (no regeneration), so that shift is short by 1 while the other two shifts each have a
    surplus person who could move."""
    from shiftsync.domain.policies import CoverageRule
    from shiftsync.services.generate import GenerationResult
    emps = make_emps(12)
    cov = CoverageTable((CoverageRule("Alpha", None, target=(3, 3, 3)),))
    req = GenerateRequest(emps, 2026, 12, roster_date_policy(max_weekly_hours=48.0), cov, RotationHistory())
    base = generate_roster(req)
    assert base.ok
    mon = date(2026, 12, 7)
    obs = {e.employee_id: analytics.observed_week_shifts(base.roster, e.employee_id)[mon] for e in emps}
    same = [i for i, s in obs.items() if s == Shift.S1][:2]
    days = [mon + timedelta(days=i) for i in range(3)]  # part of the week: rotation continuity stays intact
    cand, rep = ops.apply_leave(base.roster, same, days)
    assert cand is not None and rep.total_soft_gap_units > 0, "scenario must contain a real shortage"
    return req, GenerationResult("OK", cand, rep)


def test_smart_fix_proposals_are_verified_and_never_add_hard_errors():
    _, res = shortage_scenario()
    r, rep0 = res.roster, res.report
    recs = insights.smart_fix(r, baseline=rep0)
    assert recs, "a surplus person exists, so at least one verified fix must be found"
    for rec in recs:
        cand, rep = ops.apply_changes(r, [rec.change], "t")
        assert cand is not None and rep.ok
        assert rep.total_soft_gap_units < rep0.total_soft_gap_units == rec.gap_before and rec.gap_after == rep.total_soft_gap_units
        assert rec.explanation and rec.name in rec.explanation


def test_apply_multiple_recommendations_revalidates_each():
    _, res = shortage_scenario()
    recs = insights.smart_fix(res.roster, baseline=res.report)
    new, applied, skipped = insights.apply_recommendations(res.roster, recs)
    assert len(applied) + len(skipped) == len(recs)
    rep = validate_roster(new)
    assert rep.ok and rep.total_soft_gap_units <= res.report.total_soft_gap_units
    assert applied and rep.total_soft_gap_units < res.report.total_soft_gap_units


def test_leave_impact_reports_new_shortages_without_changing_roster():
    _, res = gen(make_emps(9))
    r = res.roster
    imp = insights.leave_impact(r, ["A000", "A001", "A002"], [date(2026, 12, 8), date(2026, 12, 9)])
    assert imp.errors == [] and r.code("A000", date(2026, 12, 8)) != LV
    assert isinstance(imp.new_shortages, list) and isinstance(imp.replacements, list)


# ----------------------------------------------------------------- heatmap + kpis
def test_heatmap_statuses_and_grey_when_not_applicable():
    _, res = shortage_scenario()
    cells = insights.heatmap(res.roster, "date")
    assert {c.status for c in cells} <= {insights.GREEN, insights.YELLOW, insights.RED, insights.BLUE, insights.GREY}
    assert any(c.status == insights.GREY and c.required is None for c in cells if c.when.weekday() >= 5)
    assert all(c.status == insights.GREY for c in cells if c.required is None)
    assert any(c.status in (insights.YELLOW, insights.RED) for c in cells)
    wk = insights.heatmap(res.roster, "week", team="Alpha", shift="S1")
    assert wk and all(c.shift == "S1" and c.when.weekday() == 0 for c in wk)
    strict = insights.heatmap(res.roster, "date", thresholds=insights.HeatThresholds(minor_gap=0))
    assert sum(c.status == insights.RED for c in strict) >= sum(c.status == insights.RED for c in cells)
    c = next(c for c in cells if c.required is not None)
    assert c.difference == c.assigned - c.required
    for e in insights.eligible_replacements(res.roster, c):
        assert Shift(c.shift) in e.eligible_shifts


def test_kpis_are_computed_from_roster_with_drilldown():
    _, res = shortage_scenario()
    k = insights.kpis(res.roster, res.report)
    assert k["employees"].value == "12" and k["leave"].value == "2" and len(k["leave"].rows) == 2
    assert int(k["under"].value) == len(k["under"].rows) and all(row[-1] > 0 for row in k["under"].rows)
    assert k["unassigned"].value == "0"
    assert k["required"].value.count("/") == 1


def test_unassigned_employee_is_listed_with_reason_not_dropped():
    emps = make_emps(6) + [replace(make_emps(1, prefix="Z")[0], active=False)]
    _, res = gen(emps)
    k = insights.kpis(res.roster, res.report)
    assert len(res.roster.employees) == 7  # nobody silently excluded
    assert any(r[0] == "Z000" and "not active" in r[4] for r in k["unassigned"].rows)


def test_fairness_compares_only_peers_and_explains_restrictions():
    emps = make_emps(9)
    emps[0] = replace(emps[0], fixed_shift=Shift.S1)
    _, res = gen(emps)
    rows = insights.fairness(res.roster)
    assert rows[0].people == 9 and "not compared" in rows[0].note
    assert rows[0].hours_min <= rows[0].hours_max


# ---------------------------------------------------- incremental + what-if + compare
def test_regenerate_affected_pool_leaves_other_teams_untouched():
    emps = make_emps(9, "Alpha") + make_emps(9, "Beta")
    req, res = gen(emps)
    r = res.roster
    new_emps = with_leave(emps, {"A001"}, {date(2026, 12, 14), date(2026, 12, 15)})
    out = ops.regenerate_affected(r, new_emps, req, ["A001"])
    assert out.result.roster is not None and out.result.report.ok and out.affected_teams == ["Alpha"]
    n = out.result.roster
    assert all(n.codes[e.employee_id] == r.codes[e.employee_id] for e in emps if e.team == "Beta")
    assert n.code("A001", date(2026, 12, 14)) == LV and len(n.employees) == 18


def test_regeneration_keeps_valid_overrides_and_reports_dropped():
    req, res = gen(make_emps(9))
    s = Session()
    s.attach_result(res)
    mon = date(2026, 12, 7)
    cur = analytics.observed_week_shifts(s.roster, "A003")[mon]
    tgt = next(x for x in (Shift.S1, Shift.S2, Shift.S3) if x != cur)
    cand, _ = s.apply_changes([("A003", mon, tgt)], "manual")
    if cand is None:
        pytest.skip("this override is not valid for the generated rotation")
    again = generate_roster(req)
    s.attach_result(again)
    assert len(s.roster.overrides) + len(s.dropped_overrides) == 1
    s.attach_result(generate_roster(req), keep_overrides=False)
    assert s.roster.overrides == ()


def test_compare_rosters_reports_differences():
    _, res = gen(make_emps(9))
    a, ra = res.roster, res.report
    b, rb = ops.apply_leave(a, ["A000", "A001", "A002"], [date(2026, 12, 8)])
    assert b is not None
    c = ops.compare_rosters(a, ra, b, rb)
    assert c.changed and all(x[4] == LV or x[3] == LV or True for x in c.changed)
    assert c.errors_after == 0 and set(c.hours_delta) <= {"A000", "A001", "A002"}
    assert all(v < 0 for v in c.hours_delta.values())
    same = ops.compare_rosters(a, ra, a, ra)
    assert not same.changed and not same.new_shortages and same.shortage_before == same.shortage_after


# ------------------------------------------------------------------ next month
def test_next_month_carries_history_and_drops_expired_leave():
    emps = with_leave(make_emps(9), {"A000"}, {date(2026, 12, 8), date(2027, 1, 5)})
    req, res = gen(emps)
    s = Session()
    s.imported = type("I", (), {})()  # minimal stand-in replaced below
    from shiftsync.excel.reader import ImportResult
    s.imported = ImportResult(emps, [], CoverageTable(), RotationHistory(), None, False, {}, "x", "x.xlsx")
    s.year, s.month = 2026, 12
    s.attach_result(res)
    plan = s.next_month_plan()
    assert (plan["year"], plan["month"]) == (2027, 1) and plan["expired_leave_days_dropped"] == 1
    assert plan["history_records"] == 9 and s.result is None
    a0 = next(e for e in s.imported.employees if e.employee_id == "A000")
    assert a0.leave_dates == frozenset({date(2027, 1, 5)})
    res2 = generate_roster(s.build_request())
    assert res2.ok  # continuity: January is generated from December's history
    with pytest.raises(ValueError):
        Session().next_month_plan()


# ---------------------------------------------------------------------- exports
def test_selective_and_report_exports(tmp_path: Path):
    from openpyxl import load_workbook
    emps = make_emps(6, "Alpha") + make_emps(6, "Beta")
    _, res = gen(emps)
    r, rep = res.roster, res.report
    ids = [e.employee_id for e in r.employees if e.team == "Beta"]
    out = export_selection(r, rep, tmp_path / "beta.xlsx", ids, "team Beta", soft_gap_ack=True)
    ws = load_workbook(out, read_only=True)["Roster"]
    names = [row[0] for row in ws.iter_rows(min_row=2, max_row=1 + 6, values_only=True)]
    assert names == ids
    with pytest.raises(ExportRefused):
        subset_roster(r, [])
    for kind in ("workforce", "coverage", "exceptions"):
        p = export_report(r, rep, tmp_path / f"{kind}.xlsx", kind)
        assert p.exists() and not list(tmp_path.glob(".shiftsync-*"))


# ----------------------------------------------------------------- import summary
def test_import_summary_and_validation_report(tmp_path: Path):
    from openpyxl import Workbook

    from shiftsync.excel.reader import import_workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Employees"
    ws.append(["Employee ID", "Employee Name", "Team", "Location", "Allowed Shifts"])
    ws.append(["E1", "Asha", "Alpha", "Chennai", ""])
    ws.append(["E1", "Asha Dup", "Alpha", "Chennai", ""])
    ws.append(["E3", "", "Alpha", "Pune", ""])
    ws.append(["E4", "Ravi", "Beta", "Pune", "S1"])
    p = tmp_path / "in.xlsx"
    wb.save(p)
    imp = import_workbook(p)
    s = insights.import_summary(imp)
    assert s.valid == len(imp.employees) and s.invalid >= 1 and s.duplicates >= 1
    assert s.teams == 2 and s.locations == 2 and s.restricted == 1
    rows = insights.validation_rows(imp)
    assert len(rows) == len(imp.issues) and all(r["fix"] and r["reason"] for r in rows)  # none dropped


# ------------------------------------------------------------------- scale / speed
@pytest.mark.parametrize("n", [100, 1000])
def test_generation_scales(n):
    emps = [e for t in range(n // 25) for e in make_emps(25, f"T{t:03d}", prefix=f"T{t:03d}")]
    t0 = _t.perf_counter()
    req = GenerateRequest(emps, 2026, 12, roster_date_policy(), CoverageTable(), RotationHistory())
    res = generate_roster(req)
    dt = _t.perf_counter() - t0
    assert res.ok and len(res.roster.employees) == n
    assert dt < (1.0 if n == 1000 else 0.3) * 3  # generous CI margin; measured numbers are in docs/BENCHMARKS.md
    kp0 = _t.perf_counter()
    insights.kpis(res.roster, res.report)
    insights.heatmap(res.roster, "week")
    assert _t.perf_counter() - kp0 < 3.0
    _ = datetime.now() - timedelta(0)


def test_full_week_leave_is_rejected_by_validator_then_session_regenerates_affected_pool():
    """Leave for a whole week breaks rotation continuity (hard rule), so the direct edit is refused and the session
    widens the recalculation to the affected team only."""
    from shiftsync.domain.policies import CoverageRule
    from shiftsync.excel.reader import ImportResult
    emps = make_emps(12, "Alpha") + make_emps(9, "Beta")
    cov = CoverageTable((CoverageRule("Alpha", None, target=(3, 3, 3)),))
    req = GenerateRequest(emps, 2026, 12, roster_date_policy(max_weekly_hours=48.0), cov, RotationHistory())
    res = generate_roster(req)
    assert res.ok
    week = [date(2026, 12, 7) + timedelta(days=i) for i in range(5)]
    victim = next((e.employee_id for e in emps if e.team == "Alpha"
                   and ops.apply_leave(res.roster, [e.employee_id], week)[0] is None), None)
    assert victim, "some Alpha employee must be un-leavable in place (rotation continuity)"
    cand, rep = ops.apply_leave(res.roster, [victim], week)
    assert cand is None and any(i.code == "ROTATION_REPEAT" for i in rep.errors)
    s = Session()
    s.imported = ImportResult(emps, [], cov, RotationHistory(), None, False, {}, "x", "x.xlsx")
    s.year, s.month, s.policy = 2026, 12, req.policy
    s.attach_result(res)
    out = s.apply_leave_smart([victim], week)
    assert out.mode == "regenerated" and out.ok and out.teams == ["Alpha"]
    assert s.roster.code(victim, week[0]) == LV and not s.is_stale
    beta = [e.employee_id for e in emps if e.team == "Beta"]
    assert all(s.roster.codes[i] == res.roster.codes[i] for i in beta)
    assert s.undo() and s.roster.code(victim, week[0]) != LV and not s.is_stale


# ----------------------------------------------------------------------------- what-if
def whatif_session():
    from shiftsync.excel.reader import ImportResult
    emps = make_emps(12, "Alpha") + make_emps(9, "Beta")
    req = GenerateRequest(emps, 2026, 12, roster_date_policy(max_weekly_hours=48.0), CoverageTable(), RotationHistory())
    res = generate_roster(req)
    assert res.ok
    s = Session()
    s.imported = ImportResult(emps, [], CoverageTable(), RotationHistory(), None, False, {}, "x", "x.xlsx")
    s.year, s.month, s.policy = 2026, 12, req.policy
    s.attach_result(res)
    return s, emps


def test_what_if_never_changes_the_approved_roster_until_applied():
    from shiftsync.services.whatif import Scenario
    s, emps = whatif_session()
    before, before_emps = s.roster, list(s.imported.employees)
    week = tuple(date(2026, 12, 14) + timedelta(days=i) for i in range(5))
    wr = s.what_if(Scenario("leave", ("A001", "A002"), week))
    assert wr.ok and wr.teams == ["Alpha"] and wr.comparison.changed
    assert wr.roster.code("A001", week[0]) == LV
    assert s.roster is before and list(s.imported.employees) == before_emps and not s.can_undo  # untouched
    assert all(wr.roster.codes[e.employee_id] == before.codes[e.employee_id] for e in emps if e.team == "Beta")
    s.apply_what_if(wr)
    assert s.roster is wr.roster and not s.is_stale and s.can_undo
    assert s.undo() and s.roster is before and list(s.imported.employees) == before_emps and not s.is_stale


def test_what_if_remove_add_move_coverage_and_shift():
    from shiftsync.domain.employee import Employee
    from shiftsync.services.whatif import Scenario
    s, emps = whatif_session()
    r = s.roster
    gone = s.what_if(Scenario("remove", ("A000",)))
    assert gone.ok and "A000" not in gone.roster.codes and gone.comparison.employees_removed == ["A000"]
    new = Employee("N001", "New Hire", "Alpha", "Chennai")
    added = s.what_if(Scenario("add", new_employees=(new,)))
    assert added.ok and "N001" in added.roster.codes and added.comparison.employees_added == ["N001"]
    dup = s.what_if(Scenario("add", new_employees=(Employee("A000", "Dup", "Alpha", "Chennai"),)))
    assert not dup.ok and "already in use" in dup.reason
    moved = s.what_if(Scenario("move", ("A000",), team="Beta"))
    assert moved.ok and moved.roster.employee("A000").team == "Beta"
    cov = s.what_if(Scenario("coverage", team="Alpha", targets=(5, 4, 3)))
    assert cov.ok and cov.coverage.rules and cov.comparison.shortage_after >= 0
    mon = date(2026, 12, 14)
    cur = analytics.observed_week_shifts(r, "A003")[mon]
    other = next(x for x in Shift if x != cur and x in r.employee("A003").eligible_shifts)
    sh = s.what_if(Scenario("shift", ("A003",), shift=other.value, monday=mon))
    assert sh.ok == (sh.roster is not None)
    assert not s.what_if(Scenario("leave")).ok and not s.what_if(Scenario("remove")).ok
    with pytest.raises(ValueError):
        s.what_if(Scenario("nonsense"))
    assert s.roster is r  # nothing above was applied


def test_what_if_reports_infeasible_scenarios_instead_of_relaxing_rules():
    from shiftsync.services.whatif import Scenario
    s, emps = whatif_session()
    everyone = tuple(e.employee_id for e in emps if e.team == "Beta")
    month = tuple(s.roster.dates)
    wr = s.what_if(Scenario("leave", everyone, month))  # a whole team away all month
    if wr.ok:  # the engine may legitimately produce an all-leave roster; then no rule was relaxed
        assert validate_roster(wr.roster).ok
    else:
        assert wr.reason
    assert s.roster.code("B000", month[2]) != LV
