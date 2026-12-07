from datetime import timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from shiftsync.scheduling.calendar_utils import month_info


@settings(max_examples=300, deadline=None)
@given(st.integers(1900, 9998), st.integers(1, 12))
def test_month_structure(year, month):
    info = month_info(year, month)
    assert info.dates[0].day == 1
    assert all(b - a == timedelta(days=1) for a, b in zip(info.dates, info.dates[1:]))
    assert (info.last + timedelta(days=1)).month != month
    assert sum(len(w.dates) for w in info.weeks) == info.days
    assert info.weekend_days == sum(1 for d in info.dates if d.weekday() >= 5)
    # full weeks have 7 days, only first/last can be partial
    for w in info.weeks[1:-1]:
        assert len(w.dates) == 7
