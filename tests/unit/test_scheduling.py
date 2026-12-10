from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from shiftsync.domain.policies import (
    AnchorStrategy,
    CoverageRule,
    CoverageTable,
    FridayMode,
    PoolBy,
    RotationHistory,
    RotationMode,
    SchedulingPolicy,
    Strategy,
    WeekendPolicy,
)
from shiftsync.domain.roster import freeze_mapping
from shiftsync.domain.shift import Shift
from shiftsync.scheduling.calendar_utils import month_info
from shiftsync.scheduling.validator import validate_roster
from shiftsync.services import analytics
from shiftsync.services.generate import GenerateRequest, apply_override, generate_roster
from tests.conftest import make_emps, roster_date_policy, strict_policy


def gen(emps, year=2026, month=12, policy=None, coverage=None, history=None):
    policy = policy or roster_date_policy()
    return generate_roster(GenerateRequest(emps, year, month, policy, coverage or CoverageTable(),
                                           history or RotationHistory()))


def weekly(res, eid):
    return analytics.observed_week_shifts(res.roster, eid)


# ------------------------------------------------------------- policy gates
def test_weekend_policy_must_be_chosen():
    r = gen(make_emps(3), policy=SchedulingPolicy())
    assert r.status == "POLICY_ERROR" and r.roster is None
    assert any("weekend policy" in d.message for d in r.diagnostics)


def test_roster_date_requires_acknowledgement():
    r = gen(make_emps(3), policy=SchedulingPolicy(weekend_policy=WeekendPolicy.ROSTER_DATE))
    assert r.status == "POLICY_ERROR"
    assert any("acknowledge" in d.message for d in r.diagnostics)


def test_invalid_month_rejected():
    r = generate_roster(GenerateRequest(make_emps(3), 2026, 13, roster_date_policy()))
    assert r.status == "POLICY_ERROR"


# ---------------------------------------------------------------- round robin
def test_six_employees_rotate_all_three_shifts_within_three_weeks():
    r = gen(make_emps(6))
    assert r.ok and r.roster.solver.strategy == "ROUND_ROBIN"
    for e in r.roster.employees:
        seq = [s for _, s in sorted(weekly(r, e.employee_id).items())]
        assert {seq[0], seq[1], seq[2]} == {Shift.S1, Shift.S2, Shift.S3}
        assert all(b == a.next() for a, b in zip(seq, seq[1:]))
    # balanced: 2/2/2 every full week
    for _, counts in analytics.weekly_distribution(r.roster)[1:-1]:
        assert counts == (2, 2, 2)


def test_weekends_wo_and_counts_every_month_of_2026_and_leap():
    for year, month in [(2026, m) for m in range(1, 13)] + [(2028, 2), (2027, 2), (2000, 2), (2100, 2)]:
        r = gen(make_emps(5), year, month)
        assert r.ok, (year, month, r.report and r.report.summary())
        info = month_info(year, month)
        for e in r.roster.employees:
            codes = r.roster.codes[e.employee_id]
            assert len(codes) == info.days
            assert codes.count("WO") == info.weekend_days
            assert sum(c in ("S1", "S2", "S3") for c in codes) == info.workdays
            for d, c in zip(info.dates, codes):
                assert (c == "WO") == (d.weekday() >= 5)


def test_rotation_changes_on_actual_mondays_not_day_8_15_22():
    r = gen(make_emps(3), 2026, 12)  # 1 Dec 2026 is a Tuesday
    codes = r.roster.codes["A000"]
    info = r.roster.info
    changes = [d for d, a, b in zip(info.dates[1:], codes, codes[1:]) if a not in ("WO",) and b not in ("WO",) and a != b]
    assert changes == []  # never changes mid-week
    first_by_week = {}
    for d, c in zip(info.dates, codes):
        if c != "WO":
            first_by_week.setdefault(d - timedelta(days=d.weekday()), c)
    assert list(first_by_week)[0] == date(2026, 11, 30)  # partial first week keyed by its real Monday


def test_partial_week_continues_across_month_boundary_and_year_end():
    emps = make_emps(7)
    dec = gen(emps, 2026, 12)
    jan = gen(emps, 2027, 1)  # same anchor, no history: absolute anchor continuity
    for e in emps:
        a = weekly(dec, e.employee_id)
        b = weekly(jan, e.employee_id)
        shared = set(a) & set(b)
        for m in shared:
            assert a[m] == b[m], "week spanning the month boundary must keep one shift"
        assert Shift.S1 in set(a.values()) | set(b.values())


def test_anchor_continuity_across_all_months_without_history():
    emps = make_emps(8) + make_emps(5, "Beta", "Pune", prefix="B")
    prev = None
    for y, m in [(2027, 12), (2028, 1), (2028, 2), (2028, 3)]:
        cur = gen(emps, y, m)
        assert cur.ok
        if prev:
            for e in emps:
                a, b = weekly(prev, e.employee_id), weekly(cur, e.employee_id)
                for mon in set(a) & set(b):
                    assert a[mon] == b[mon]
        prev = cur


def test_leap_day_roster_has_29_columns():
    r = gen(make_emps(4), 2028, 2)
    assert r.roster.info.days == 29 and len(r.roster.codes["A000"]) == 29


def test_history_makes_months_chain_exactly():
    emps = make_emps(7)
    pol = roster_date_policy(anchor_strategy=AnchorStrategy.BASE_MONDAY)
    feb = gen(emps, 2028, 2, pol)
    hist = RotationHistory({h.employee_id: h for h in analytics.next_history(feb.roster)})
    mar = gen(emps, 2028, 3, pol, history=hist)
    assert mar.ok and mar.roster.solver.strategy == "ROUND_ROBIN"
    for e in emps:
        a, b = weekly(feb, e.employee_id), weekly(mar, e.employee_id)
        last = max(a)
        first = min(b)
        if first == last:
            assert a[last] == b[first]
        else:
            assert b[first] == a[last].next()


def test_base_monday_gives_initial_priority_counts():
    r = gen(make_emps(10), policy=roster_date_policy(anchor_strategy=AnchorStrategy.BASE_MONDAY))
    first_week = analytics.weekly_distribution(r.roster)[0][1]
    assert first_week == (4, 3, 3)  # remainder to S1 first
    nxt = analytics.weekly_distribution(r.roster)[1][1]
    assert nxt == (3, 4, 3)  # strict rotation rotates the quota - never a fixed 4/3/3
    assert r.roster.solver.anchor_date == date(2026, 11, 30)


def test_round_robin_forced_on_unsupported_case_is_rejected():
    emps = make_emps(4)
    emps[0] = replace(emps[0], fixed_shift=Shift.S1)
    r = gen(emps, policy=roster_date_policy(strategy=Strategy.ROUND_ROBIN))
    assert r.status == "POLICY_ERROR" and any(d.code == "ROUND_ROBIN_UNSUPPORTED" for d in r.diagnostics)


def test_deterministic_repeatable_output():
    emps = make_emps(9) + make_emps(7, "Beta", prefix="B")
    for strat in (Strategy.AUTO, Strategy.CP_SAT):
        a = gen(emps, policy=roster_date_policy(strategy=strat))
        b = gen(emps, policy=roster_date_policy(strategy=strat))
        assert dict(a.roster.codes) == dict(b.roster.codes)


# ------------------------------------------------------------------ solver
def test_flexible_fair_holds_fixed_4_3_3_every_week():
    cov = CoverageTable((CoverageRule("Alpha", None, target=(4, 3, 3)),))
    r = gen(make_emps(10), policy=roster_date_policy(strategy=Strategy.CP_SAT), coverage=cov)
    assert r.ok and r.roster.solver.strategy == "CP_SAT"
    for _, counts in analytics.weekly_distribution(r.roster):
        assert counts == (4, 3, 3)
    for e in r.roster.employees:  # nobody repeats a shift in consecutive weeks
        seq = [s for _, s in sorted(weekly(r, e.employee_id).items())]
        assert all(a != b for a, b in zip(seq, seq[1:]))
    assert r.report.soft_gaps == []


def test_strict_cycle_with_fixed_hard_quotas_is_infeasible_with_actionable_message():
    cov = CoverageTable((CoverageRule("Alpha", None, minimum=(4, 3, 3), maximum=(4, 3, 3)),))
    pol = roster_date_policy(rotation_mode=RotationMode.STRICT_CYCLE, strategy=Strategy.CP_SAT)
    r = gen(make_emps(10), policy=pol, coverage=cov)
    assert r.status == "INFEASIBLE" and r.roster is None
    msg = " ".join(d.message + d.hint for d in r.diagnostics)
    assert "STRICT_CYCLE" in msg and "4/3/3" in msg and "FLEXIBLE_FAIR" in msg


def test_hard_quotas_work_with_flexible_rotation():
    cov = CoverageTable((CoverageRule("Alpha", None, minimum=(4, 3, 3), maximum=(4, 3, 3)),))
    r = gen(make_emps(10), policy=roster_date_policy(strategy=Strategy.CP_SAT), coverage=cov)
    assert r.ok


def test_s1_priority_then_s2_then_overflow_s3_or_s2():
    cov = CoverageTable((CoverageRule("Alpha", None, target=(4, 3, None)),))
    r = gen(make_emps(10), policy=roster_date_policy(strategy=Strategy.CP_SAT), coverage=cov)
    for _, c in analytics.weekly_distribution(r.roster):
        assert c == (4, 3, 3)
    ids = frozenset(e.employee_id for e in make_emps(10))  # explicit approved repeat exceptions
    r2 = gen(make_emps(10), policy=roster_date_policy(strategy=Strategy.CP_SAT, overflow_shift=Shift.S2,
                                                      repeat_exceptions=ids), coverage=cov)
    assert r2.ok
    for _, c in analytics.weekly_distribution(r2.roster):
        assert c[0] == 4 and c[2] == 0 and c[1] == 6
    # not enough people: S1 filled before S2 before S3
    cov3 = CoverageTable((CoverageRule("Alpha", None, target=(4, 3, 3)),))
    ids5 = frozenset(e.employee_id for e in make_emps(5))
    r3 = gen(make_emps(5), policy=roster_date_policy(strategy=Strategy.CP_SAT, repeat_exceptions=ids5), coverage=cov3)
    for _, c in analytics.weekly_distribution(r3.roster):
        assert c[0] == 4 and c[1] == 1 and c[2] == 0


def test_small_teams_report_uncovered_shifts_not_errors():
    r1 = gen(make_emps(1))
    r2 = gen(make_emps(2))
    for r in (r1, r2):
        assert r.ok
        assert r.report.soft_gaps  # uncovered shifts shown as soft gaps
    assert {g.shift for g in r1.report.soft_gaps} <= {"S1"}


def test_no_borrowing_between_teams_and_locations():
    emps = make_emps(3, "A1", "X", prefix="a") + make_emps(3, "A1", "Y", prefix="b") + make_emps(3, "B1", "X", prefix="c")
    r = gen(emps, policy=roster_date_policy(pool_by=PoolBy.TEAM_LOCATION))
    rows = analytics.coverage_rows(r.roster)
    assert len({(x.team, x.location) for x in rows}) == 3
    for row in rows:
        if row.on_date.weekday() < 5:
            assert sum(row.counts) <= 3


def test_fixed_shift_leave_and_allowed_restrictions():
    emps = make_emps(8)
    emps[0] = replace(emps[0], fixed_shift=Shift.S1)
    emps[1] = replace(emps[1], allowed_shifts=frozenset({Shift.S1, Shift.S3}))
    emps[2] = replace(emps[2], leave_dates=frozenset({date(2026, 12, 9), date(2026, 12, 10)}))
    emps[3] = replace(emps[3], start_date=date(2026, 12, 14))
    emps[4] = replace(emps[4], active=False)
    r = gen(emps, policy=roster_date_policy())
    assert r.ok and r.roster.solver.strategy == "CP_SAT"
    assert set(weekly(r, emps[0].employee_id).values()) == {Shift.S1}
    assert Shift.S2 not in set(weekly(r, emps[1].employee_id).values())
    c = r.roster.codes[emps[2].employee_id]
    assert c[8] == "LV" and c[9] == "LV"
    c = r.roster.codes[emps[3].employee_id]
    assert c[0] == "NA" and c[13] != "NA"
    assert set(r.roster.codes[emps[4].employee_id]) <= {"NA", "WO"}
    totals = analytics.employee_totals(r.roster, emps[2].employee_id)
    assert totals.workdays + totals.wo + totals.other == 31 and totals.other == 2


def test_min_rest_makes_same_week_shift_choice_respect_rest():
    # 16h rest cannot be met by any daily repeat of a 9h15m shift in one week -> infeasible with clear diagnostic
    r = gen(make_emps(3), policy=roster_date_policy(min_rest_hours=16.0, strategy=Strategy.CP_SAT))
    assert r.status == "INFEASIBLE"


# ------------------------------------------------------------ weekend policy
def test_strict_weekend_without_friday_rule_never_uses_s2_in_friday_weeks():
    r = gen(make_emps(6), policy=strict_policy(FridayMode.NONE))
    assert r.ok and r.roster.solver.strategy == "CP_SAT"
    assert r.report.weekend_touching_intervals == 0
    for e in r.roster.employees:
        c = r.roster.codes[e.employee_id]
        for d, code in zip(r.roster.dates, c):
            if d.weekday() == 4:
                assert code != "S2"
    assert any(d.code == "FRIDAY_S2_PROHIBITED" for d in r.diagnostics)


def test_strict_weekend_strict_cycle_without_exception_is_rejected():
    r = gen(make_emps(6), policy=strict_policy(FridayMode.NONE, rotation_mode=RotationMode.STRICT_CYCLE))
    assert r.status == "INFEASIBLE" and r.roster is None


def test_strict_weekend_with_alternate_friday_allows_s2_weeks():
    r = gen(make_emps(6), policy=strict_policy(FridayMode.ALTERNATE))
    assert r.ok and r.report.weekend_touching_intervals == 0
    assert any("S2A" in r.roster.codes[e.employee_id] for e in r.roster.employees)


def test_strict_weekend_with_friday_exemption_shows_xo_and_reconciles():
    r = gen(make_emps(6), policy=strict_policy(FridayMode.EXEMPT))
    assert r.ok
    saw_xo = False
    for e in r.roster.employees:
        t = analytics.employee_totals(r.roster, e.employee_id)
        assert t.workdays + t.wo + t.other == r.roster.info.days
        saw_xo |= t.other > 0
    assert saw_xo


def test_roster_date_policy_reports_carryover_warning():
    r = gen(make_emps(6), policy=roster_date_policy())
    assert r.ok and r.report.carryovers
    assert any(i.code == "FRIDAY_S2_CARRYOVER" for i in r.report.warnings)
    assert r.report.weekend_touching_intervals == len(r.report.carryovers)


def test_s2_last_day_of_month_rollover_in_carry_forward():
    emps = make_emps(6)
    r = gen(emps, 2026, 12, roster_date_policy(anchor_strategy=AnchorStrategy.BASE_MONDAY))
    hist = {h.employee_id: h for h in analytics.next_history(r.roster)}
    s2_last = [h for h in hist.values() if r.roster.codes[h.employee_id][-1] == "S2"]
    assert s2_last, "31 Dec 2026 is a Thursday: someone is on S2"
    for h in s2_last:
        assert h.last_end.date() == date(2027, 1, 1) and (h.last_end.hour, h.last_end.minute) == (0, 30)


# --------------------------------------------------------------- validator
def _tamper(roster, eid, idx, code):
    codes = dict(roster.codes)
    row = list(codes[eid])
    row[idx] = code
    codes[eid] = tuple(row)
    return replace(roster, codes=freeze_mapping(codes))


def test_validator_catches_tampered_rosters():
    r = gen(make_emps(6))
    base = r.roster
    eid = "A000"
    # Saturday not WO (1 Dec 2026 is Tue -> index 4 is Sat 5 Dec)
    assert base.dates[4].weekday() == 5
    assert not validate_roster(_tamper(base, eid, 4, "S1")).ok
    # weekday WO
    assert any(i.code == "WEEKDAY_WO" for i in validate_roster(_tamper(base, eid, 1, "WO")).errors)
    # mixed shift in a week
    cur = base.codes[eid][1]
    other = "S3" if cur != "S3" else "S1"
    assert any(i.code == "WEEK_MIXED" for i in validate_roster(_tamper(base, eid, 2, other)).errors)
    # unknown code
    assert any(i.code == "BAD_CODE" for i in validate_roster(_tamper(base, eid, 1, "ZZ")).errors)
    # unexplained leave
    assert not validate_roster(_tamper(base, eid, 1, "LV")).ok
    # missing employee row
    codes = dict(base.codes)
    codes.pop(eid)
    assert not validate_roster(replace(base, codes=freeze_mapping(codes))).ok


def test_validator_catches_hard_coverage_violation_and_rotation_repeat():
    cov = CoverageTable((CoverageRule("Alpha", None, minimum=(1, 0, 0)),))
    r = gen(make_emps(3), policy=roster_date_policy(strategy=Strategy.CP_SAT), coverage=cov)
    assert r.ok
    from shiftsync.services.analytics import observed_week_shifts
    base = r.roster
    # force one employee to repeat a shift in two consecutive weeks
    eid = "A000"
    obs = sorted(observed_week_shifts(base, eid).items())
    (_m1, s1), (m2, _s2) = obs[1], obs[2]
    codes = list(base.codes[eid])
    for i, d in enumerate(base.dates):
        if d - timedelta(days=d.weekday()) == m2 and codes[i] != "WO":
            codes[i] = s1.value
    d = dict(base.codes)
    d[eid] = tuple(codes)
    bad = validate_roster(replace(base, codes=freeze_mapping(d)))
    assert any(i.code == "ROTATION_REPEAT" for i in bad.errors)


def test_validator_strict_weekend_flags_friday_s2():
    r = gen(make_emps(6), policy=strict_policy(FridayMode.ALTERNATE))
    base = r.roster
    eid = next(e.employee_id for e in base.employees if "S2A" in base.codes[e.employee_id])
    i = list(base.codes[eid]).index("S2A")
    bad = validate_roster(_tamper(base, eid, i, "S2"))
    assert any(x.code in ("WEEKEND_INTERVAL", "FRIDAY_S2_UNMAPPED") for x in bad.errors)


# ------------------------------------------------------------- overrides
def test_manual_override_is_validated_and_recorded():
    r = gen(make_emps(6))
    base = r.roster
    mondays = sorted(analytics.observed_week_shifts(base, "A000"))
    cand, rep = apply_override(base, "A000", mondays[2], Shift.S3 if analytics.observed_week_shifts(base, "A000")[mondays[2]] != Shift.S3 else Shift.S1, "swap approved by manager")
    assert cand is not None and rep.ok and cand.overrides[0].reason == "swap approved by manager"
    # in STRICT_CYCLE mode the same override is recorded as an approved rotation exception
    strict = gen(make_emps(6), policy=roster_date_policy(rotation_mode=RotationMode.STRICT_CYCLE)).roster
    sm = sorted(analytics.observed_week_shifts(strict, "A000"))
    cur = analytics.observed_week_shifts(strict, "A000")[sm[2]]
    cand2, rep2 = apply_override(strict, "A000", sm[2], cur.next(), "needs coverage")
    assert cand2 is not None and any(w == "approved manual override" for _, _, w in rep2.rotation_exceptions)
    with pytest.raises(ValueError):
        apply_override(base, "A000", mondays[2], Shift.S1, "  ")


def test_manual_override_that_breaks_hard_rules_is_rejected():
    emps = make_emps(5)
    emps[0] = replace(emps[0], allowed_shifts=frozenset({Shift.S1, Shift.S3}))
    r = gen(emps)
    base = r.roster
    m = sorted(analytics.observed_week_shifts(base, emps[0].employee_id))[1]
    cand, rep = apply_override(base, emps[0].employee_id, m, Shift.S2, "test")
    assert cand is None and any(i.code == "NOT_ELIGIBLE" for i in rep.errors)


def test_history_conflict_reported_not_inferred():
    emps = make_emps(3)
    from shiftsync.domain.policies import HistoryRecord
    h = RotationHistory({"A000": HistoryRecord("A000", date(2027, 3, 1), Shift.S1)})
    r = gen(emps, 2026, 12, history=h)
    assert r.status == "POLICY_ERROR" and any(d.code == "HISTORY_AFTER_MONTH_START" for d in r.diagnostics)


def test_history_lock_continues_shift_in_first_partial_week_with_solver():
    from shiftsync.domain.policies import HistoryRecord
    emps = make_emps(3)
    h = RotationHistory({e.employee_id: HistoryRecord(e.employee_id, date(2026, 11, 30), Shift.S3, None, (1, 1, 1))
                         for e in emps})
    r = gen(emps, 2026, 12, policy=roster_date_policy(strategy=Strategy.CP_SAT), history=h)
    assert r.ok
    for e in emps:
        assert weekly(r, e.employee_id)[date(2026, 11, 30)] == Shift.S3  # same Monday -> same shift


def test_default_pools_by_team_across_locations():
    emps = make_emps(3, "A1", "X", prefix="a") + make_emps(3, "A1", "Y", prefix="b") + make_emps(3, "B1", "X", prefix="c")
    r = gen(emps)
    assert {(x.team) for x in analytics.coverage_rows(r.roster)} == {"A1", "B1"}
    # 6 people in team A1 spread evenly over the three shifts every week
    for _, counts in analytics.weekly_distribution(r.roster, "A1"):
        assert counts == (2, 2, 2)


def test_team_shift_table_filters_one_team_and_carries_phone():
    emps = make_emps(3, "A1", "X", prefix="a", phone="+91 90000 00001") + make_emps(2, "B1", "X", prefix="c")
    r = gen(emps)
    mondays, rows = analytics.team_shift_table(r.roster, "A1")
    assert len(rows) == 3 and {x["team"] for x in rows} == {"A1"}
    assert all(x["phone"] == "+91 90000 00001" for x in rows)
    assert all(len(x["weeks"]) == len(mondays) and all(w is not None for w in x["weeks"]) for x in rows)
    assert len(analytics.team_shift_table(r.roster, None)[1]) == 5
    assert analytics.team_names(r.roster) == ["A1", "B1"]
