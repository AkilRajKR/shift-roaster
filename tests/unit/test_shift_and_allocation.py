from datetime import date

from shiftsync.domain.shift import SHIFT_DEFS, Shift, elapsed_hours, get_tz, interval_for
from shiftsync.scheduling.allocation import balanced_counts, fill_by_targets, rotation_count_preview


def test_all_shifts_nine_fifteen_elapsed():
    tz = get_tz("Asia/Kolkata")
    for s in Shift:
        st, en = interval_for(date(2026, 3, 10), s.value, tz)
        assert abs(elapsed_hours(st, en) - 9.25) < 1e-9


def test_s2_ends_next_day_even_across_month_and_year():
    tz = get_tz("Asia/Kolkata")
    st, en = interval_for(date(2026, 12, 31), "S2", tz)
    assert en.date() == date(2027, 1, 1) and (en.hour, en.minute) == (0, 30)
    st, en = interval_for(date(2028, 2, 28), "S2", tz)
    assert en.date() == date(2028, 2, 29)
    st, en = interval_for(date(2028, 2, 29), "S2", tz)
    assert en.date() == date(2028, 3, 1)


def test_s3_starts_same_date_after_midnight():
    st, en = interval_for(date(2026, 5, 4), "S3", get_tz("Asia/Kolkata"))
    assert st.date() == en.date() == date(2026, 5, 4) and (st.hour, st.minute) == (0, 15)


def test_friday_s2_ends_saturday():
    st, en = interval_for(date(2026, 12, 4), "S2", get_tz("Asia/Kolkata"))
    assert en.weekday() == 5


def test_shift_cycle():
    assert Shift.S1.next() == Shift.S2 and Shift.S2.next() == Shift.S3 and Shift.S3.next() == Shift.S1
    assert SHIFT_DEFS[Shift.S2].ends_next_day


def test_balanced_counts_priority_s1_then_s2():
    assert balanced_counts(9) == (3, 3, 3)
    assert balanced_counts(10) == (4, 3, 3)
    assert balanced_counts(11) == (4, 4, 3)
    assert balanced_counts(1) == (1, 0, 0)
    assert balanced_counts(2) == (1, 1, 0)
    assert balanced_counts(0) == (0, 0, 0)


def test_fill_by_targets_overflow():
    assert fill_by_targets(10, (4, 3, None), Shift.S3) == (4, 3, 3)
    assert fill_by_targets(10, (4, 3, None), Shift.S2) == (4, 6, 0)
    assert fill_by_targets(5, (4, 3, 3), Shift.S3) == (4, 1, 0)  # S1 first, then S2


def test_strict_rotation_rotates_the_counts():
    assert rotation_count_preview((4, 3, 3), 3) == [(4, 3, 3), (3, 4, 3), (3, 3, 4)]
