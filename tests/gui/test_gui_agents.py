"""v3.3 GUI: assistant panel, Leave desk, Pre-flight check and Month autopilot."""
from __future__ import annotations

from datetime import date

from openpyxl import load_workbook
from PySide6.QtWidgets import QMessageBox, QPushButton

from shiftsync.services.assistant import Action
from shiftsync.ui.widgets.agent_dialogs import AutopilotDialog, LeaveDeskDialog, PreflightDialog
from tests.gui.test_gui_lifecycle import pump, ready  # noqa: F401  (fixture)


def idle(win):
    pump(win, lambda: not win.busy)


def test_assistant_toggle_greeting_and_state_aware_agents(win, qtbot, template):
    assert not win.assistant.isVisible()
    win.btn_assistant.click()
    assert win.assistant.isVisible() and "not an AI" in win.assistant._log[0][1]
    assert not win.assistant.btn_leave.isEnabled() and not win.assistant.btn_check.isEnabled()  # no roster yet
    labels = [win.assistant.chips.itemAt(i).widget().text() for i in range(win.assistant.chips.count())]
    assert "Choose workbook" in labels
    win.btn_assistant.click()
    assert not win.assistant.isVisible()


def test_chat_answers_and_buttons_run_real_actions(ready, qtbot):  # noqa: F811
    win = ready
    win.toggle_assistant()
    p = win.assistant
    assert p.btn_leave.isEnabled() and p.btn_check.isEnabled() and p.btn_auto.isEnabled()
    p.input.setText("how many hours")
    p.send()
    assert "Planned hours" in p._log[-1][1] and p._log[-2] == ("user", "how many hours")
    p.input.setText("export")
    p.send()
    texts = [p.chips.itemAt(i).widget().text() for i in range(p.chips.count())]
    assert {"Complete workbook", "Monthly roster", "Analytical report"} <= set(texts)
    win._assistant_do(Action("Open Monthly Roster", "goto_roster"))
    assert win.stack.currentIndex() == 1
    win._assistant_do(Action("Open Smart Fix", "open_smartfix"))
    assert win.stack.currentIndex() == 0 and win.p_overview.views.tabText(win.p_overview.views.currentIndex()) == "Smart Fix"


def test_leave_desk_applies_typed_requests_as_one_undoable_step(ready, qtbot, monkeypatch):  # noqa: F811
    win = ready
    s = win.session
    emp = s.roster.employees[0]
    seen = {}

    def fake_exec(self):
        self.edit.setPlainText(f"{emp.employee_id} 8-9 Dec\nnobody 9 Dec")
        self.read()
        seen["requests"], seen["issues"] = len(self.parse.requests), len(self.parse.issues)
        return 1
    monkeypatch.setattr(LeaveDeskDialog, "exec", fake_exec)
    undo = len(s._undo)
    win.open_leave_desk()
    idle(win)
    assert seen == {"requests": 1, "issues": 1}  # the unreadable line is reported, not dropped
    i = {d: k for k, d in enumerate(s.roster.dates)}
    assert s.roster.codes[emp.employee_id][i[date(2026, 12, 8)]] == "LV"
    assert len(s._undo) == undo + 1 and "Leave applied" in win.lbl_status.text()
    assert s.result.report.ok and win.lbl_badge.text() in ("Modified", "Unsaved")


def test_assistant_leave_sentence_then_button_applies(ready, qtbot):  # noqa: F811
    win = ready
    win.toggle_assistant()
    emp = win.session.roster.employees[1]
    win.assistant.input.setText(f"{emp.name} 10 Dec leave")
    win.assistant.send()
    btn = next(win.assistant.chips.itemAt(i).widget() for i in range(win.assistant.chips.count())
               if win.assistant.chips.itemAt(i).widget().text().startswith("Apply"))
    assert "LV" not in win.session.roster.codes[emp.employee_id]  # typing changed nothing
    btn.click()
    idle(win)
    assert "LV" in win.session.roster.codes[emp.employee_id]


def test_preflight_dialog_shows_checks_and_runs_the_chosen_action(ready, qtbot, monkeypatch):  # noqa: F811
    win = ready
    shown = {}

    def fake_exec(self):
        shown["verdict"] = self.windowTitle()
        shown["buttons"] = [b.text() for b in self.findChildren(QPushButton)]
        self.chosen = "open_report"
        return 1
    monkeypatch.setattr(PreflightDialog, "exec", fake_exec)
    opened = []
    monkeypatch.setattr(win, "view_report", lambda: opened.append(1))
    win.run_preflight()
    idle(win)
    assert shown["verdict"] == "Pre-flight check" and "Export complete workbook" in shown["buttons"]
    assert opened == [1]


def test_autopilot_prepares_next_month_end_to_end(ready, qtbot, monkeypatch, tmp_path):  # noqa: F811
    win = ready
    s = win.session
    out_dir = tmp_path / "exports"

    def fake_exec(self):
        self.folder.setText(str(out_dir))
        return 1
    monkeypatch.setattr(AutopilotDialog, "exec", fake_exec)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(win, "confirm_discard", lambda: True)
    win.run_autopilot()
    pump(win, lambda: not win.busy and any(out_dir.glob("*.xlsx")) if out_dir.exists() else False, timeout=120)
    idle(win)
    files = list(out_dir.glob("*.xlsx"))
    assert len(files) == 1 and files[0].name == "ShiftFlow_Roster_and_Report_2027_01.xlsx"
    assert (s.roster.info.year, s.roster.info.month) == (2027, 1)
    wb = load_workbook(files[0], read_only=True)
    assert "Monthly Summary" in wb.sheetnames
    assert [m.label for m in s.store.list()][:1] and s.save_state == "Saved"
    assert win._autopilot is None


def test_autopilot_does_nothing_when_cancelled(ready, qtbot, monkeypatch):  # noqa: F811
    win = ready
    before = win.session.roster
    monkeypatch.setattr(AutopilotDialog, "exec", lambda self: 0)
    win.run_autopilot()
    assert win.session.roster is before and not win.busy and win._autopilot is None


def test_clear_chat_erases_the_conversation_but_keeps_the_roster(ready, qtbot):  # noqa: F811
    win = ready
    win.toggle_assistant()
    p = win.assistant
    assert p.btn_clear.isVisible() and p.btn_clear.isEnabled()  # the greeting is already there
    p.input.setText("how many hours")
    p.send()
    assert len(p._log) == 3 and p.btn_clear.isEnabled()
    roster = win.session.roster
    p.btn_clear.click()
    assert p._log == [] and not p.btn_clear.isEnabled() and p.input.text() == ""
    assert "Chat cleared" in p.view.toPlainText() and "Planned hours" not in p.view.toPlainText()
    texts = [p.chips.itemAt(i).widget().text() for i in range(p.chips.count())]
    assert "Check the roster" in texts  # suggestions for the current state are still there
    assert win.session.roster is roster  # clearing the chat never touches the roster
    p.input.setText("export")
    p.send()
    assert len(p._log) == 2 and p.btn_clear.isEnabled()
