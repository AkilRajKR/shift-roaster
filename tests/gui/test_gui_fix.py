"""'Fix all & Generate': one click from a workbook with duplicate IDs to a generated roster."""
from __future__ import annotations

from pathlib import Path

from tests.gui.test_gui import load, set_policy

DATA = Path(__file__).resolve().parents[1] / "data" / "expanded_with_duplicates.xlsx"


def test_one_click_fixes_duplicates_and_generates(win, qtbot):
    load(win, qtbot, DATA)
    ov = win.p_overview
    s = win.session
    assert s.imported.errors and ov.stack.currentWidget() is ov._ready_page
    # the user is never stuck: one visible button on the page and the top-bar button both offer the fix
    assert ov.btn_ready_fix.isVisible() and win.btn_generate.isEnabled() and win.btn_generate.text() == "Fix all && Generate"
    assert "duplicate" in ov.ready_banner.msg.text().lower() and "Fix all" in ov.ready_banner.msg.text()
    s.set_month(2026, 12)
    set_policy(win)
    ov.btn_ready_fix.click()
    qtbot.waitUntil(lambda: not win.busy and s.roster is not None, timeout=60000)
    assert not s.imported.errors and s.imported.can_schedule and s.imported.fixes
    assert len(s.roster.employees) == 161  # every person is in the roster: 8 repeats merged, 3 renumbered, none lost
    assert s.result.report.ok  # independent validation: no hard-rule violation
    assert ov.stack.currentWidget() is not ov._ready_page
    assert "fixed automatically" in ov.banner.msg.text()
    rows = {e.employee_id for e in s.imported.employees}
    assert {"E101", "E101-2", "E061-2", "E011-2"} <= rows
    assert "Fix all" not in win.btn_generate.text()


def test_topbar_generate_also_fixes_then_generates(win, qtbot):
    load(win, qtbot, DATA)
    win.session.set_month(2026, 12)
    set_policy(win)
    win.btn_generate.click()
    qtbot.waitUntil(lambda: not win.busy and win.session.roster is not None, timeout=60000)
    assert not win.session.imported.errors


def test_no_blocking_error_dialog_on_import(win, qtbot, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(self.text()) or 0)
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: shown.append(a[2]) or 0)
    load(win, qtbot, DATA)
    assert not shown and "problem" in win.lbl_status.text()
