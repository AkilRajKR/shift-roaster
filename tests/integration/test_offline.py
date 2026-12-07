"""The app must work with no network and no database."""
from __future__ import annotations

import socket
import sys

import pytest

from shiftsync.domain.policies import FridayMode, SchedulingPolicy, WeekendPolicy
from shiftsync.excel.reader import import_workbook
from shiftsync.excel.template import write_template
from shiftsync.services.export import export_roster
from shiftsync.services.generate import GenerateRequest, generate_roster


def test_full_pipeline_with_sockets_blocked(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    src = write_template(tmp_path / "in.xlsx")
    imp = import_workbook(src)
    pol = SchedulingPolicy(weekend_policy=WeekendPolicy.STRICT_CALENDAR, friday_mode=FridayMode.ALTERNATE)
    res = generate_roster(GenerateRequest(imp.employees, 2026, 12, pol, imp.coverage, imp.history, "in.xlsx"))
    assert res.ok
    out = export_roster(res.roster, res.report, tmp_path / "out.xlsx", source_path=src,
                        source_sha256=imp.sha256, allow_overwrite=False, soft_gap_ack=True)
    assert out.exists()


@pytest.mark.parametrize("mod", ["sqlite3", "sqlalchemy", "requests", "urllib3", "httpx", "aiohttp", "anthropic", "openai"])
def test_no_database_or_network_libraries_imported_by_app(mod):
    import shiftsync.services.export  # noqa: F401
    import shiftsync.services.generate  # noqa: F401
    import shiftsync.ui.main_window  # noqa: F401

    assert mod not in sys.modules, f"{mod} was imported by the application"
