from __future__ import annotations

import os
import socket

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from shiftsync.domain.employee import Employee
from shiftsync.domain.policies import FridayMode, SchedulingPolicy, WeekendPolicy


@pytest.fixture(autouse=True)
def isolated_history(monkeypatch, tmp_path_factory):
    """Saved-roster history goes to a throw-away folder, never to the real home directory."""
    monkeypatch.setenv("SHIFTSYNC_HOME", str(tmp_path_factory.mktemp("shiftsync_home")))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """ShiftSync must work with the network disabled: any attempt to open a socket fails the test."""
    def boom(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)


def make_emps(n: int, team: str = "Alpha", loc: str = "Chennai", prefix: str | None = None, **kw) -> list[Employee]:
    p = prefix or team[:1].upper()
    return [Employee(f"{p}{i:03d}", f"{team} person {i}", team, loc, **kw) for i in range(n)]


def roster_date_policy(**kw) -> SchedulingPolicy:
    return SchedulingPolicy(weekend_policy=WeekendPolicy.ROSTER_DATE, acknowledge_roster_date_carryover=True, **kw)


def strict_policy(friday: FridayMode = FridayMode.ALTERNATE, **kw) -> SchedulingPolicy:
    return SchedulingPolicy(weekend_policy=WeekendPolicy.STRICT_CALENDAR, friday_mode=friday, **kw)
