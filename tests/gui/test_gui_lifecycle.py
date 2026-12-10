"""v3.1 GUI: state-driven dashboard, New Roster menu, saved rosters, Monthly Report window, Export menu."""
from __future__ import annotations

import time
from datetime import date

import pytest
from openpyxl import load_workbook
from PySide6.QtWidgets import QApplication, QMessageBox

from shiftsync.domain.policies import FridayMode, SchedulingPolicy, WeekendPolicy
from shiftsync.ui.widgets.lifecycle_dialogs import MonthPickDialog
from tests.gui.test_gui import generate, load


@pytest.fixture
def ready(win, qtbot, template):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    generate(win, qtbot)
    assert win.session.result.ok
    return win


def pump(win, until, timeout=90):
    t0 = time.time()
    while not until() and time.time() - t0 < timeout:
        QApplication.processEvents()
        time.sleep(0.02)
    assert until()


def choose_in_box(monkeypatch, label):
    """Make every QMessageBox click the button with this text (the headless fixture otherwise returns immediately)."""
    seen = []

    def fake_exec(self):
        btns = {b.text(): b for b in self.buttons()}
        seen.append((self.text(), list(btns)))
        self._picked = btns[label]
        return 0
    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda self: getattr(self, "_picked", None))
    return seen


def visible(win):
    return {n for n in ("btn_choose", "btn_generate", "btn_newroster", "btn_regenerate", "btn_report", "btn_export",
                        "lbl_badge") if getattr(win, n).isVisible()}


def test_controls_follow_the_state(win, qtbot, template, tmp_path):
    assert visible(win) == {"btn_generate"} and win.session.roster_state == "none"
    assert win.p_overview.stack.currentIndex() == 0
    load(win, qtbot, template)
    assert visible(win) == {"btn_choose", "btn_generate"} and win.p_overview.stack.currentIndex() == 2
    win.session.set_month(2026, 12)
    generate(win, qtbot)
    assert visible(win) == {"btn_newroster", "btn_regenerate", "btn_report", "btn_export", "lbl_badge"}
    assert win.p_overview.stack.currentIndex() == 1 and win.lbl_badge.text() == "Unsaved"
    assert win.btn_history.isVisible() is False  # nothing saved yet -> no empty selector
    win.save_history()
    assert win.lbl_badge.text() == "Saved" and win.btn_history.isVisible()
    assert [a.text() for a in win.new_menu.actions()] == [
        "Generate for Next Month", "Generate for a Different Month…", "Generate Using a New Excel File…",
        "Regenerate Current Month"]
    assert [a.text() for a in win.export_menu.actions() if a.text()] == [
        "Monthly Roster", "Monthly Analytical Report", "Complete Roster and Report", "Save to saved rosters"]


def test_overview_shows_essential_monthly_kpis_and_one_report_action(ready):
    ov = ready.p_overview
    txt = ov.summary.text()
    assert "working days" in txt and "assigned" in txt and "scheduling exception" in txt
    assert ready.btn_report.text() == "View Monthly Report" and not hasattr(ov, "btn_report")


def test_badge_unsaved_saved_modified_and_back(ready):
    s = ready.session
    ready.save_history()
    assert ready.lbl_badge.text() == "Saved"
    e = s.roster.employees[0]
    d = next(x for x in s.roster.dates if x.weekday() < 5 and s.roster.code(e.employee_id, x) in ("S1", "S2", "S3"))
    s.apply_leave({e.employee_id}, {d})
    ready.refresh_all()
    assert ready.lbl_badge.text() == "Modified" and "modified" in ready.windowTitle()
    s.undo()
    ready.refresh_all()
    assert ready.lbl_badge.text() == "Saved"


def test_new_roster_next_month_generates_with_continuity_and_comparison(ready, monkeypatch):
    s = ready.session
    ready.save_history()
    ready.act_next.trigger()
    pump(ready, lambda: not ready.busy and s.roster is not None and s.roster.info.month == 1)
    assert s.roster_state == "generated" and s.monthly_report().has_comparison
    assert ready.lbl_badge.text() == "Unsaved"  # the new month is not saved yet; December still is


def test_new_roster_different_month_dialog(ready, monkeypatch):
    s = ready.session
    ready.save_history()
    monkeypatch.setattr(MonthPickDialog, "exec", lambda self: (self.cb_month.setCurrentIndex(2), self.sp_year.setValue(2027), 1)[2])
    ready.act_other.trigger()
    pump(ready, lambda: not ready.busy and s.roster is not None and s.roster.info.month == 3)
    assert (s.roster.info.year, s.roster.info.month) == (2027, 3)
    dlg = MonthPickDialog(ready, s, (2027, 3))
    dlg.cb_month.setCurrentIndex(2)
    dlg.sp_year.setValue(2027)
    dlg._update()
    assert not dlg.bb.button(dlg.bb.StandardButton.Ok).isEnabled() and "Regenerate" in dlg.hint.text()
    dlg.cb_month.setCurrentIndex(3)
    assert "fresh" in dlg.hint.text() or "continue" in dlg.hint.text()


def test_regenerate_keeps_approved_changes_and_undo_restores(ready, monkeypatch):
    from shiftsync.domain.shift import Shift
    from shiftsync.services.ops import apply_changes
    s = ready.session
    r = s.roster
    e = r.employees[3]
    wk = r.info.weeks[2].monday
    for sh in (Shift.S1, Shift.S2, Shift.S3):
        cand, rep = apply_changes(r, [(e.employee_id, wk, sh)], "approved")
        if cand is not None and cand.week_shifts[e.employee_id][wk] != r.week_shifts[e.employee_id][wk]:
            s.replace_roster(cand, rep)
            break
    before = s.roster
    assert before.overrides
    asked = []
    monkeypatch.setattr(ready, "confirm", lambda title, text, yes="Continue": (asked.append((title, text)), True)[1])
    ready.btn_regenerate.click()
    pump(ready, lambda: not ready.busy and s.roster is not before)
    assert asked and "Undo" in asked[0][1]  # the unsaved roster is protected by a light confirmation
    assert s.roster.overrides and s.undo() and s.roster is before


def test_safety_dialog_offers_save_export_continue_cancel(ready, monkeypatch):
    s = ready.session
    assert s.has_unsaved_roster
    seen = choose_in_box(monkeypatch, "Cancel")
    assert ready.confirm_discard() is False
    assert set(seen[0][1]) == {"Save to saved rosters", "Export Excel…", "Continue without saving", "Cancel"}
    choose_in_box(monkeypatch, "Save to saved rosters")
    assert ready.confirm_discard() is True and s.save_state == "Saved"
    s.unsaved = True
    choose_in_box(monkeypatch, "Continue without saving")
    assert ready.confirm_discard() is True


def test_nothing_is_discarded_when_the_user_cancels_next_month(ready, monkeypatch):
    s = ready.session
    first = s.roster
    choose_in_box(monkeypatch, "Cancel")
    ready.act_next.trigger()
    assert s.roster is first and (s.year, s.month) == (2026, 12) and not ready.busy


def test_failed_regeneration_keeps_the_roster_on_screen(ready, monkeypatch):
    s = ready.session
    first = s.roster
    ready.session.set_policy(SchedulingPolicy(weekend_policy=WeekendPolicy.STRICT_CALENDAR, friday_mode=FridayMode.NONE))
    ready.p_settings.load_policy(s.policy)
    shown = []
    monkeypatch.setattr(ready, "_show_failure", lambda res, kept: shown.append(kept))
    monkeypatch.setattr(ready, "confirm", lambda *a, **k: True)
    ready.btn_regenerate.click()
    pump(ready, lambda: not ready.busy)
    assert shown == [True] and s.roster is first


def test_saved_rosters_menu_opens_a_previous_month_for_edit_and_export(ready, qtbot, tmp_path, monkeypatch):
    s = ready.session
    ready.save_history()
    ready.act_next.trigger()
    pump(ready, lambda: not ready.busy and s.roster is not None and s.roster.info.month == 1)
    ready.save_history()
    ready._fill_history_menu()
    labels = [a.text() for a in ready.history_menu.actions() if a.text()]
    assert labels[0].startswith("January 2027") and labels[1].startswith("December 2026")
    assert "(open)" in labels[0]
    monkeypatch.setattr(ready, "confirm_discard", lambda: True)
    ready.history_menu.actions()[1].trigger()  # open December
    assert s.roster_state == "historical" and (s.year, s.month) == (2026, 12) and ready.lbl_badge.text() == "Saved"
    assert "Viewing the saved roster" in ready.p_overview.banner.msg.text()
    assert ready.cb_month.currentIndex() == 11 and ready.sp_year.value() == 2026
    assert visible(ready) == {"btn_newroster", "btn_regenerate", "btn_report", "btn_export", "lbl_badge"}
    out = tmp_path / "dec.xlsx"
    monkeypatch.setattr(ready, "_ask_save", lambda *a, **k: (str(out), False))
    ready.export_acts["complete"].trigger()
    pump(ready, lambda: not ready.busy)
    assert load_workbook(out, read_only=True).sheetnames[1] == "Employee Roster"


def test_unreadable_saved_file_is_reported_not_deleted(ready):
    ready.save_history()
    bad = ready.session.store.root / "2020-01.json"
    bad.write_text("{oops", encoding="utf-8")
    ready._fill_history_menu()
    assert any("could not be read" in a.text() for a in ready.history_menu.actions()) and bad.exists()
    ready.open_history(2020, 1)
    assert ready.errors and "could not be read" in ready.errors[-1][1] and bad.exists()


def test_monthly_report_window_is_visual_filters_and_auto_refreshes(ready):
    ready.save_history()
    ready.btn_report.click()
    dlg = ready.report_dialog
    assert dlg.isVisible() and dlg.report is not None and dlg.windowTitle() == "Monthly Report"
    # a verdict banner, five headline tiles and charts instead of walls of text
    assert dlg.visual.verdict in ("ok", "attention", "bad") and len(dlg.visual.tiles) == 5
    assert dlg.cards["weeks"].isVisibleTo(dlg) and dlg.cards["grid"].isVisibleTo(dlg)
    leave_before = sum(v for _, v in dlg.visual.leave_weeks)  # the sample workbook already has some leave
    assert not dlg.card_delta.isVisibleTo(dlg)  # no previous month: no comparison card
    assert dlg.cb["team"].count() == 5 and dlg.cb["week"].count() == 6
    n_all = len(dlg.report.table("employees").rows)
    dlg.cb["team"].setCurrentIndex(1)
    dlg._rebuild()
    assert len(dlg.report.table("employees").rows) < n_all
    dlg.reset_filters()
    assert len(dlg.report.table("employees").rows) == n_all
    # an edit refreshes the open window by itself, including the new leave chart
    s = ready.session
    e = s.roster.employees[0]
    d = next(x for x in s.roster.dates if x.weekday() < 5 and s.roster.code(e.employee_id, x) in ("S1", "S2", "S3"))
    s.apply_leave({e.employee_id}, {d})
    ready.refresh_all()
    row = [r for r in dlg.report.table("employees").rows if r[0] == e.employee_id][0]
    assert row[8] == 1 and "modified" in dlg.lbl_summary.text()
    assert dlg.cards["leave"].isVisibleTo(dlg)
    assert sum(v for _, v in dlg.visual.leave_weeks) == leave_before + 1
    assert any("leave" in f.text for f in dlg.visual.findings)
    dlg.close()


def test_build_visual_is_derived_from_the_real_roster(ready):
    from shiftsync.services.report import ReportFilter
    s = ready.session
    rep = s.monthly_report(ReportFilter())
    from shiftsync.services.report import build_visual
    vis = build_visual(rep, s.roster, ReportFilter())
    assert [t[0] for t in vis.tiles] and vis.grid_teams and vis.grid_weeks
    assert len(vis.grid) == len(vis.grid_teams) * len(vis.grid_weeks)
    assert vis.deltas == () and vis.previous_label == ""  # no previous month, so nothing to compare
    assert (vis.verdict == "bad") == (rep.hard_count > 0)


def test_report_window_shows_comparison_only_when_a_previous_month_exists(ready):
    s = ready.session
    ready.save_history()
    ready.act_next.trigger()
    pump(ready, lambda: not ready.busy and s.roster is not None and s.roster.info.month == 1)
    ready.btn_report.click()
    assert ready.report_dialog.report.section("comparison") is not None
    ready.report_dialog.close()


def test_export_menu_report_and_complete(ready, tmp_path, monkeypatch):
    for kind, sheets_has_roster in (("report", False), ("complete", True)):
        out = tmp_path / f"{kind}.xlsx"
        monkeypatch.setattr(ready, "_ask_save", lambda *a, _o=out, **k: (str(_o), False))
        monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
        ready.export_acts[kind].trigger()
        pump(ready, lambda: not ready.busy)
        names = load_workbook(out, read_only=True).sheetnames
        assert ("Employee Roster" in names) is sheets_has_roster and names[0] == "Monthly Summary"
    assert ready.session.save_state == "Saved"  # exporting the complete workbook also kept it in Saved rosters


def test_default_filenames_have_month_and_year(ready):
    from shiftsync.services.export import report_filename
    assert report_filename(ready.session.roster, "complete") == "ShiftFlow_Roster_and_Report_2026_12.xlsx"


def test_export_report_is_blocked_for_stale_roster(ready):
    ready.change_month(1)
    assert not ready.export_acts["report"].isEnabled() and not ready.export_acts["roster"].isEnabled()
    assert not ready.act_next.isEnabled() and ready.btn_regenerate.isEnabled()
    _ = date


def test_page_indexes_show_the_right_page(win, qtbot, template):
    """Indexes are only useful if they point at the page the user should see (guards a page-order mix-up)."""
    ov = win.p_overview
    assert ov.stack.widget(0).findChild(type(ov.btn_choose)) is ov.btn_choose  # empty state: the big button
    load(win, qtbot, template)
    assert ov.stack.currentWidget() is ov._ready_page and ov.ready_title.isVisible() and not ov.views.isVisible()
    win.session.set_month(2026, 12)
    generate(win, qtbot)
    assert ov.stack.currentWidget() is not ov._ready_page and ov.views.isVisible() and not ov.ready_title.isVisible()
