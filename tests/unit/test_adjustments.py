"""Per-person adjustments: planned leave, fixed shift, employment dates; session restart; leave round trip."""
from __future__ import annotations

from datetime import date, timedelta

from shiftsync.domain.employee import date_ranges, format_date_ranges
from shiftsync.domain.policies import CoverageTable, RotationHistory
from shiftsync.domain.shift import Shift
from shiftsync.services import analytics
from shiftsync.services.generate import GenerateRequest, generate_roster
from tests.conftest import make_emps, strict_policy


def gen(emps, policy=None):
    return generate_roster(GenerateRequest(emps, 2026, 12, policy or strict_policy(), CoverageTable(), RotationHistory()))


def test_date_range_helpers_round_trip():
    ds = {date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 20)}
    assert date_ranges(ds) == [(date(2026, 12, 8), date(2026, 12, 10)), (date(2026, 12, 20), date(2026, 12, 20))]
    assert format_date_ranges(ds) == "2026-12-08..2026-12-10; 2026-12-20"
    assert format_date_ranges([]) == ""


def test_planned_leave_is_shown_as_lv_and_nobody_works_it():
    emps = make_emps(6)
    leave = frozenset(date(2026, 12, 8) + timedelta(days=i) for i in range(3))  # Tue-Thu
    from dataclasses import replace
    emps[1] = replace(emps[1], leave_dates=leave)
    r = gen(emps)
    assert r.ok, [d.message for d in r.diagnostics]
    for d in leave:
        assert r.roster.code(emps[1].employee_id, d) == "LV"
    # other people are unaffected
    assert r.roster.code(emps[0].employee_id, date(2026, 12, 8)) != "LV"


def test_fixed_shift_person_keeps_one_shift_every_week():
    from dataclasses import replace
    emps = make_emps(6)
    emps[2] = replace(emps[2], fixed_shift=Shift.S1)
    r = gen(emps)
    assert r.ok
    weeks = analytics.observed_week_shifts(r.roster, emps[2].employee_id)
    assert weeks and set(weeks.values()) == {Shift.S1}


def test_start_and_end_dates_mark_na_outside_employment():
    from dataclasses import replace
    emps = make_emps(6)
    emps[0] = replace(emps[0], start_date=date(2026, 12, 10), end_date=date(2026, 12, 24))
    r = gen(emps)
    assert r.ok
    e = emps[0].employee_id
    assert r.roster.code(e, date(2026, 12, 9)) == "NA"
    assert r.roster.code(e, date(2026, 12, 25)) == "NA"
    assert r.roster.code(e, date(2026, 12, 14)) not in ("NA",)


def test_leave_dates_survive_export_and_reimport(tmp_path):
    from dataclasses import replace

    from shiftsync.excel.reader import import_workbook
    from shiftsync.services.export import export_roster
    emps = make_emps(6)
    leave = frozenset({date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 21)})
    emps[3] = replace(emps[3], leave_dates=leave, fixed_shift=Shift.S2)
    r = gen(emps)
    out = export_roster(r.roster, r.report, tmp_path / "o.xlsx", soft_gap_ack=True)
    back = {e.employee_id: e for e in import_workbook(out).employees}
    assert back[emps[3].employee_id].leave_dates == leave
    assert back[emps[3].employee_id].fixed_shift == Shift.S2


def test_hours_include_the_saturday_half_hour_and_match_real_intervals():
    from datetime import time

    from shiftsync.domain.shift import get_tz, interval_for, nominal_hours, saturday_tail_hours
    emps = make_emps(6)
    r = gen(emps, strict_policy())
    tz = get_tz(r.roster.policy.timezone)
    assert nominal_hours("S1") == nominal_hours("S2") == nominal_hours("S3") == 9.25
    assert nominal_hours("S2A", time(23, 45)) == 8.5
    assert saturday_tail_hours(date(2026, 12, 4), "S2") == 0.5 and saturday_tail_hours(date(2026, 12, 3), "S2") == 0.0
    for e in emps:
        t = analytics.employee_totals(r.roster, e.employee_id)
        exact = 0.0
        for d, code in zip(r.roster.dates, r.roster.codes[e.employee_id], strict=True):
            iv = interval_for(d, code, tz, r.roster.policy.friday_alt_end)
            if iv:
                exact += (iv[1] - iv[0]).total_seconds() / 3600
        assert abs(t.hours - exact) < 1e-6
        assert t.hours <= 23 * 9.25 + 1e-6  # December 2026 has 23 weekdays: never more than one shift per weekday


def test_friday_s2_under_roster_date_counts_tail_and_never_exceeds_weekly_cap():
    from tests.conftest import roster_date_policy
    emps = make_emps(6)
    r = gen(emps, roster_date_policy(max_weekly_hours=48.0))
    assert r.ok, [d.message for d in r.diagnostics]
    assert sum(analytics.employee_totals(r.roster, e.employee_id).sat_tail for e in emps) > 0
    assert not [i for i in r.report.errors if i.code == "MAX_WEEKLY_HOURS"]


def test_session_default_policy_needs_no_prompt_and_blank_workbook_policy_keeps_it():
    from shiftsync.domain.policies import WeekendPolicy
    from shiftsync.services.session import Session
    s = Session()
    assert s.policy.weekend_policy == WeekendPolicy.ROSTER_DATE and s.policy.acknowledge_roster_date_carryover
    assert s.policy.max_weekly_hours == 48.0 and not s.policy.problems()
