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
