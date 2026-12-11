"""v3.1: JSON round trip and the local roster history."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime

import pytest

from shiftsync.domain.policies import CoverageRule, CoverageTable, RotationHistory
from shiftsync.domain.shift import Shift
from shiftsync.scheduling.validator import validate_roster
from shiftsync.services.generate import GenerateRequest, generate_roster
from shiftsync.services.history_store import HistoryStore, validation_status
from shiftsync.services.serialize import SerializeError, decode, encode
from tests.conftest import make_emps, roster_date_policy


def make(y=2026, m=12, n=8, **kw):
    emps = make_emps(n, "Alpha") + make_emps(n, "Beta", "Pune")
    emps[0] = replace(emps[0], leave_dates=frozenset({date(y, m, 8)}), phone="123")
    cov = CoverageTable((CoverageRule("Alpha", target=(2, 2, 2)),))
    res = generate_roster(GenerateRequest(emps, y, m, roster_date_policy(max_weekly_hours=48.0), cov, RotationHistory(), "f.xlsx"))
    assert res.ok
    return res.roster, res.report


def test_encode_decode_is_lossless_and_whitelisted():
    r, _ = make()
    assert decode(encode(r.policy)) == r.policy
    assert decode(encode(list(r.employees))) == list(r.employees)
    assert decode(encode(r.coverage)) == r.coverage
    with pytest.raises(SerializeError):
        decode({"$": "os.system"})
    with pytest.raises(SerializeError):
        encode(object())


def test_save_load_round_trip_revalidates(tmp_path):
    r, rep = make()
    st = HistoryStore(tmp_path)
    meta = st.save(r, rep)
    assert meta.employee_count == 16 and meta.status in ("Valid", "Valid, with warnings")
    sr, rep2 = st.load_validated(2026, 12)
    r2 = sr.roster
    assert dict(r2.codes) == dict(r.codes) and r2.employees == r.employees and r2.policy == r.policy
    assert r2.coverage == r.coverage and r2.info == r.info and r2.groups == r.groups
    assert r2.week_shifts == r.week_shifts and r2.overrides == r.overrides
    # equality alone would pass for plain strings ("S1" == Shift.S1): the types must be restored too
    assert all(isinstance(sh, Shift) for ws in r2.week_shifts.values() for sh in ws.values())
    assert all(isinstance(e.allowed_shifts, frozenset) and all(isinstance(x, Shift) for x in e.allowed_shifts)
               for e in r2.employees)
    assert type(r2.policy.weekend_policy) is type(r.policy.weekend_policy)
    assert rep2.ok and len(rep2.errors) == len(rep.errors)
    assert [m.key for m in st.list()] == [(2026, 12)]


def test_overrides_and_history_survive(tmp_path):
    from shiftsync.services.ops import apply_changes
    r, rep = make()
    e = r.employees[3]
    wk = r.info.weeks[1].monday
    for sh in (Shift.S1, Shift.S2, Shift.S3):
        cand, _ = apply_changes(r, [(e.employee_id, wk, sh)], "approved")
        if cand is not None:
            r = cand
            break
    rep = validate_roster(r)
    st = HistoryStore(tmp_path)
    st.save(r, rep)
    r2 = st.load(2026, 12).roster
    assert r2.overrides == r.overrides


def test_resave_archives_previous_and_keeps_only_a_few(tmp_path):
    r, rep = make()
    st = HistoryStore(tmp_path)
    for i in range(8):
        st.save(r, rep, now=datetime(2026, 12, 1, 10, 0, i).astimezone())
    assert len(st.list()) == 1
    assert len(st.archived(2026, 12)) == 5


def test_corrupt_and_newer_files_are_reported_not_deleted(tmp_path):
    r, rep = make()
    st = HistoryStore(tmp_path)
    st.save(r, rep)
    bad = tmp_path / "2026-11.json"
    bad.write_text("{not json", encoding="utf-8")
    assert [m.key for m in st.list()] == [(2026, 12)]
    assert st.problems and "2026-11.json" in st.problems[0] and bad.exists()
    with pytest.raises(SerializeError):
        st.load(2026, 11)
    with pytest.raises(SerializeError):
        st.load(2025, 1)


def test_previous_month_lookup(tmp_path):
    r, rep = make(m=11)
    st = HistoryStore(tmp_path)
    assert st.previous(2026, 12) is None
    st.save(r, rep)
    assert st.previous(2026, 12).info.month == 11
    assert st.previous(2027, 1) is None


def test_status_label():
    r, rep = make()
    assert validation_status(rep) in ("Valid", "Valid, with warnings")
