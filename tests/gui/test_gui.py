from __future__ import annotations

import time
from pathlib import Path

from openpyxl import Workbook, load_workbook
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog

from shiftsync.domain.policies import FridayMode, SchedulingPolicy, Strategy, WeekendPolicy
from shiftsync.ui import theme
from shiftsync.ui.models.roster_model import N_FIXED


def load(win, qtbot, path):
    win.load_file(str(path))
    qtbot.waitUntil(lambda: not win.busy and win.session.imported is not None, timeout=30000)


def set_policy(win, **kw):
    pol = SchedulingPolicy(weekend_policy=WeekendPolicy.STRICT_CALENDAR, friday_mode=FridayMode.ALTERNATE, **kw)
    win.session.set_policy(pol)
    win.p_settings.load_policy(pol)


def generate(win, qtbot):
    win.generate()
    qtbot.waitUntil(lambda: not win.busy, timeout=60000)


def test_startup_state_and_navigation(win, qtbot):
    assert win.stack.count() == 3  # Overview, Monthly Roster, Settings
    # only two sidebar entries; coverage details and settings open from buttons
    assert [b.text() for b, _ in win.nav_buttons] == ["Overview", "Monthly Roster"]
    assert not hasattr(win, "p_import")
    assert not win.btn_generate.isEnabled()
    for i in range(3):
        win.goto(i)
        assert win.stack.currentIndex() == i
    win.goto(0)
    ov = win.p_overview
    assert ov.stack.currentIndex() == 0  # empty state: one big "Choose workbook" button
    assert ov.btn_choose.text() == "Choose workbook" and ov.btn_choose.minimumHeight() >= 100
    assert ov.cards["employees"].value.text() == "N/A"  # no fake KPIs before import
    # v3.1: one control per state - the big button is the only upload control while nothing is loaded
    assert not win.btn_choose.isVisible() and not win.btn_newroster.isVisible() and not win.btn_export.isVisible()
    assert win.btn_generate.isVisible() and not win.btn_report.isVisible()
    for gone in ("btn_template", "btn_mapping"):
        assert not hasattr(win, gone) and not hasattr(ov, gone)


def test_theme_toggle_applies_to_app_and_widgets(win, qtbot):
    win.apply_theme("light")
    assert theme.tokens().name == "light" and theme.LIGHT.bg in win.app.styleSheet() and theme.LIGHT.accent in win.app.styleSheet()
    win.toggle_theme()
    assert theme.tokens().name == "dark" and theme.DARK.bg in win.app.styleSheet() and theme.LIGHT.bg not in win.app.styleSheet()
    assert win.btn_theme.text() == "Light"
    assert callable(win.show_help)
    win.toggle_theme()
    assert theme.tokens().name == "light"


def test_import_opens_overview_with_automatic_columns(win, qtbot, template):
    load(win, qtbot, template)
    imp = win.session.imported
    assert imp.can_schedule and len(imp.employees) == 28
    assert win.stack.currentIndex() == 0 and win.p_overview.stack.currentIndex() == 2  # compact "ready to generate" page
    assert win.btn_choose.text() == "Change file" and win.btn_choose.isVisible()
    assert win.btn_generate.isEnabled()
    assert win.p_overview.cards["employees"].value.text() == "28"
    assert {e.team for e in imp.employees} == {"Automation", "Development", "Support", "Quality Assurance"}


def test_choose_workbook_buttons_open_the_file_picker(win, qtbot, template, monkeypatch):
    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName",
                        staticmethod(lambda *a, **k: (asked.append(a[1]) or str(template), "")))
    win.p_overview.btn_choose.click()  # the big button of the empty state
    qtbot.waitUntil(lambda: win.session.imported is not None and not win.busy, timeout=30000)
    assert asked and len(win.session.imported.employees) == 28
    win.btn_choose.click()  # "Change file" in the top bar picks another workbook once one is loaded
    qtbot.waitUntil(lambda: not win.busy, timeout=30000)
    assert len(asked) == 2


def test_import_errors_are_reported_and_one_click_fixes_them(win, qtbot, tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Employees"
    ws.append(["Employee ID", "Employee Name", "Team"])
    ws.append(["E1", "A", "T"])
    ws.append(["E1", "B", "T"])
    p = tmp_path / "bad.xlsx"
    wb.save(p)
    load(win, qtbot, p)
    assert not win.session.imported.can_schedule  # scheduling waits until the problem is resolved ...
    assert win.btn_generate.isEnabled() and "Fix all" in win.btn_generate.text()  # ... which takes one click
    assert not win.errors  # no blocking pop-up
    assert "duplicate" in win.p_overview.ready_banner.msg.text().lower()  # reported once, not silently dropped
    win.session.set_month(2026, 12)
    set_policy(win)
    win.btn_generate.click()
    qtbot.waitUntil(lambda: not win.busy and win.session.roster is not None, timeout=60000)
    assert len(win.session.roster.employees) == 2 and not win.session.imported.errors  # both people kept


def test_malformed_file_shows_error_dialog(win, qtbot, tmp_path):
    bad = tmp_path / "broken.xlsx"
    bad.write_bytes(b"this is not a workbook")
    win.load_file(str(bad))
    qtbot.waitUntil(lambda: not win.busy, timeout=15000)
    assert win.errors and "not a valid" in win.errors[-1][1]
    assert win.session.imported is None


def test_policy_gate_then_generate_and_dashboard(win, qtbot, template, monkeypatch):
    load(win, qtbot, template)
    win.session.set_policy(SchedulingPolicy())  # nothing chosen
    from shiftsync.ui.widgets.policy_dialog import WeekendPolicyDialog
    monkeypatch.setattr(WeekendPolicyDialog, "exec", lambda self: 0)  # user cancels the chooser
    win.generate()
    assert win.session.policy.weekend_policy is None
    assert win.session.result is None
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    r = win.session.roster
    assert r is not None and win.session.result.ok
    assert win.stack.currentIndex() == 0  # v3: stay on the Overview (summary first); the roster is one click away
    k = win.p_overview.cards
    win.goto(0)
    assert k["employees"].value.text() == "28"
    assert "31 days = 23 weekdays + 8 weekend days" in win.p_overview.cal_note.text()  # calendar facts live in the Month tab
    assert k["planned"].value.text() != "N/A"
    assert win.p_roster.btn_export.isEnabled()


def test_month_change_marks_stale_and_disables_export(win, qtbot, template):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    assert win.session.can_export and not win.session.is_stale
    win.change_month(1)
    assert (win.session.year, win.session.month) == (2027, 1)
    assert win.session.is_stale and not win.session.can_export
    assert win.btn_regenerate.isVisible() and win.btn_regenerate.isEnabled() and not win.btn_generate.isVisible()
    win.goto(1)
    assert not win.p_roster.btn_export.isEnabled()
    assert "STALE" in win.p_roster.banner.msg.text()
    win.change_month(-1)
    assert not win.session.is_stale  # same month and policy again -> up to date
    # a policy change also makes it stale
    set_policy(win, min_rest_hours=9.0)
    assert win.session.is_stale


def test_month_year_controls_cover_year_boundary_and_leap(win, qtbot):
    win.session.set_month(2026, 12)
    win._sync_month_controls()
    win.change_month(1)
    assert (win.session.year, win.session.month) == (2027, 1) and win.sp_year.value() == 2027
    win.cb_month.setCurrentIndex(1)
    win.sp_year.setValue(2028)
    assert (win.session.year, win.session.month) == (2028, 2)
    win.goto(0)
    assert "29 days" in win.p_overview.cal_note.text() and "leap year" in win.p_overview.cal_note.text()


def test_roster_grid_filters_sort_week_view_and_frozen_columns(win, qtbot, template):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    win.goto(1)
    pg = win.p_roster
    model, proxy, view = pg.model, pg.proxy, pg.view
    assert model.rowCount() == 28 and model.columnCount() == N_FIXED + 31 + 7  # S1,S2,S3,Work,WO,Other,Hours
    # header: calendar order 01..31 with weekday names
    assert model.headerData(N_FIXED, Qt.Orientation.Horizontal) == "01\nTue"
    assert model.headerData(N_FIXED + 30, Qt.Orientation.Horizontal) == "31\nThu"
    # filters
    pg.f_team.setCurrentIndex(pg.f_team.findData("Support"))
    assert proxy.rowCount() == 6
    pg.f_loc.setCurrentIndex(pg.f_loc.findData("Chennai"))
    assert proxy.rowCount() == 3
    pg.f_team.setCurrentIndex(0)
    pg.f_loc.setCurrentIndex(0)
    pg.search.setText("priya")
    qtbot.waitUntil(lambda: proxy.rowCount() == 1, timeout=2000)  # search is debounced (150 ms)
    pg.search.setText("")
    qtbot.waitUntil(lambda: proxy.rowCount() == 28, timeout=2000)
    pg.f_shift.setCurrentIndex(pg.f_shift.findData("S2A"))
    assert 0 < proxy.rowCount() < 28
    pg.f_shift.setCurrentIndex(0)
    assert proxy.rowCount() == 28 and "FILTERED" not in pg.note.text()
    pg.search.setText("a")
    qtbot.waitUntil(lambda: "FILTERED" in pg.note.text(), timeout=2000)
    pg.search.setText("")
    qtbot.waitUntil(lambda: "FILTERED" not in pg.note.text(), timeout=2000)
    # sorting changes row order only, never the calendar column order
    cols_before = [model.headerData(c, Qt.Orientation.Horizontal) for c in range(model.columnCount())]
    pg._toggle_sort(1)
    names = [proxy.index(r, 1).data() for r in range(proxy.rowCount())]
    assert names == sorted(names, key=str.casefold)
    pg._toggle_sort(1)
    assert [proxy.index(r, 1).data() for r in range(proxy.rowCount())] == sorted(names, key=str.casefold, reverse=True)
    assert cols_before == [model.headerData(c, Qt.Orientation.Horizontal) for c in range(model.columnCount())]
    pg._toggle_sort(1)  # third click restores original grouped order
    assert [proxy.index(r, 0).data() for r in range(3)] == [model.employee_at(i).employee_id for i in range(3)]
    # week view hides other dates, month view restores
    idx = pg.view_mode.findData(pg.view_mode.itemData(2))
    pg.view_mode.setCurrentIndex(idx)
    hidden = [c for c in range(N_FIXED, N_FIXED + 31) if view.isColumnHidden(c)]
    assert len(hidden) == 31 - 7 and model.rowCount() == 28
    pg.view_mode.setCurrentIndex(0)
    assert not any(view.isColumnHidden(c) for c in range(N_FIXED, N_FIXED + 31))
    # frozen identifier columns exist and share the model + selection
    fv = view.frozen_view()
    assert fv.model() is view.model() and fv.selectionModel() is view.selectionModel()
    assert all(fv.isColumnHidden(c) for c in range(N_FIXED, model.columnCount()))
    assert not any(fv.isColumnHidden(c) for c in range(N_FIXED))
    # tooltips show real shift timing incl. next-day end
    s2 = next((r, c) for r in range(model.rowCount()) for c in range(N_FIXED, N_FIXED + 31) if model.index(r, c).data() == "S2")
    tip = model.index(*s2).data(Qt.ItemDataRole.ToolTipRole)
    assert "15:15 - 00:30" in tip and "ends next day" in tip
    # text codes are always present (colour is never the only cue)
    assert model.index(*s2).data() == "S2"


def test_group_collapse_and_summary_footer(win, qtbot, template):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    win.goto(1)
    pg = win.p_roster
    pg.proxy.set_collapsed({("Support", "Chennai"), ("Support", "Bengaluru")})
    assert pg.proxy.rowCount() == 28 - 6
    pg._update_summary()
    total_first_day = sum(pg.summary_model.data(pg.summary_model.index(r, N_FIXED)) for r in range(3))
    assert total_first_day == pg.summary_model.data(pg.summary_model.index(3, N_FIXED)) == 22 - 1  # one employee starts later


def test_inspector_and_override_rejection(win, qtbot, template, monkeypatch):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    win.goto(1)
    pg = win.p_roster
    pg.view.selectRow(0)
    pg.view.setCurrentIndex(pg.proxy.index(0, 2))
    assert "Weekly sequence" in pg.inspector.body.text() and "Source:" in pg.inspector.body.text()
    from shiftsync.domain.shift import Shift
    from shiftsync.services.generate import apply_override
    r = win.session.roster
    emp = next(e for e in r.employees if e.allowed_shifts != e.allowed_shifts.__class__(Shift))
    cand, rep = apply_override(r, emp.employee_id, sorted(__import__("shiftsync.services.analytics", fromlist=["x"]).observed_week_shifts(r, emp.employee_id))[1], Shift.S3, "needed")
    assert (cand is None) == (not rep.ok)


def test_export_full_flow_and_reupload(win, qtbot, template, tmp_path, monkeypatch):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    out = tmp_path / "ShiftFlow_Roster_2026_12.xlsx"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(out), "")))
    assert win.session.has_unsaved_roster
    win.export_roster()
    qtbot.waitUntil(lambda: not win.busy, timeout=60000)
    assert out.exists() and not win.session.has_unsaved_roster and win.session.saved_path == out
    wb = load_workbook(out, read_only=True)
    assert "Roster" in wb.sheetnames and "Rotation History" in wb.sheetnames
    # re-upload as next month's input
    load(win, qtbot, out)
    assert win.session.imported.can_schedule and len(win.session.imported.history) == 28
    win.session.set_month(2027, 1)
    set_policy(win)
    generate(win, qtbot)
    assert win.session.result.ok and win.session.roster.history.records


def test_export_blocked_when_invalid_or_stale_and_input_overwrite_guard(win, qtbot, template, tmp_path, monkeypatch):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    # no roster -> export refuses with a message, nothing written
    win.export_roster()
    assert win.errors and "no valid" in win.errors[-1][1].lower()
    generate(win, qtbot)
    win.change_month(1)  # stale
    win.errors.clear()
    win.export_roster()
    assert win.errors
    win.change_month(-1)
    # choose the INPUT workbook as the destination -> refused, file untouched
    before = template.read_bytes()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(template), "")))
    win.errors.clear()
    win.export_roster()
    qtbot.waitUntil(lambda: not win.busy, timeout=30000)
    assert win.errors and "input workbook" in win.errors[-1][1]
    assert template.read_bytes() == before


def test_unsaved_roster_prompts_before_replace_and_close(win, qtbot, template, monkeypatch):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    assert win.session.has_unsaved_roster
    calls = []
    monkeypatch.setattr(type(win), "confirm_discard", lambda self: (calls.append(1), False)[1])
    win.load_file(str(template))
    assert calls and not win.busy and win.session.roster is not None  # discard refused -> nothing replaced
    ev = __import__("PySide6.QtGui", fromlist=["QCloseEvent"]).QCloseEvent()
    win.closeEvent(ev)
    assert not ev.isAccepted()


def test_infeasible_generation_shows_diagnostics_not_roster(win, qtbot, template):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    from shiftsync.domain.policies import RotationMode
    win.session.set_policy(SchedulingPolicy(weekend_policy=WeekendPolicy.STRICT_CALENDAR, friday_mode=FridayMode.NONE,
                                            rotation_mode=RotationMode.STRICT_CYCLE))
    generate(win, qtbot)
    res = win.session.result
    assert res.roster is None and res.status in ("INFEASIBLE", "POLICY_ERROR")
    assert win.session.roster is None and not win.session.can_export
    win.goto(1)
    assert "No valid roster" in win.p_roster.banner.msg.text()
    assert not hasattr(win.p_roster, "btn_diag")  # the diagnostic export is offered by the failure dialog instead


def test_progress_and_cancellation(win, qtbot):
    from shiftsync.domain.employee import Employee
    from shiftsync.domain.policies import CoverageTable, RotationHistory
    from shiftsync.excel.reader import ImportResult
    emps = [Employee(f"E{t}{i:02d}", f"N{i}", f"Team{t}", "L") for t in range(120) for i in range(8)]
    emps[0] = type(emps[0])(**{**emps[0].__dict__, "fixed_shift": __import__("shiftsync.domain.shift", fromlist=["Shift"]).Shift.S1})
    win.session.imported = ImportResult(emps, [], CoverageTable(), RotationHistory(), None, False, {}, "x", "big.xlsx")
    win.session.path = Path("big.xlsx")
    win.session.set_month(2026, 12)
    win.session.set_policy(SchedulingPolicy(weekend_policy=WeekendPolicy.ROSTER_DATE,
                                            acknowledge_roster_date_carryover=True, strategy=Strategy.CP_SAT))
    seen = []
    win.generate()
    win._job.worker.progress.connect(lambda s, f: seen.append(s))
    qtbot.waitUntil(lambda: win.busy and win.btn_cancel.isVisible(), timeout=5000)
    win.cancel_job()
    qtbot.waitUntil(lambda: not win.busy, timeout=60000)
    assert win.session.roster is None
    assert "Cancelled" in win.lbl_status.text()


def test_large_grid_performance(win, qtbot):
    from shiftsync.domain.employee import Employee
    from shiftsync.services.generate import GenerateRequest, generate_roster
    from tests.conftest import roster_date_policy
    emps = [Employee(f"E{i:05d}", f"Name {i}", f"Team{i % 40}", f"Loc{i % 3}") for i in range(5000)]
    res = generate_roster(GenerateRequest(emps, 2026, 12, roster_date_policy()))
    assert res.ok
    win.session.set_month(2026, 12)
    win.session.set_policy(roster_date_policy())
    win.session.attach_result(res)
    t0 = time.perf_counter()
    win.goto(1)
    win.p_roster.view.scrollToBottom()
    win.p_roster._update_summary()
    win.p_roster.f_team.setCurrentIndex(3)
    elapsed = time.perf_counter() - t0
    assert elapsed < 8, elapsed  # virtual model: only visible cells are ever painted
    assert win.p_roster.proxy.rowCount() == 125


def test_accessibility_names_and_keyboard_shortcuts(win, qtbot):
    assert win.btn_prev.accessibleName() == "Previous month"
    assert win.p_roster.view.accessibleName() == "Roster grid"
    assert win.nav_buttons[1][0].shortcut().toString() == "Ctrl+2"
    for b, _ in win.nav_buttons:
        assert b.focusPolicy() != Qt.FocusPolicy.NoFocus


def test_dropping_an_xlsx_on_the_window_imports_it(win, qtbot, template):
    from PySide6.QtCore import QMimeData, QPoint, QUrl
    from PySide6.QtCore import Qt as _Qt
    from PySide6.QtGui import QDropEvent
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(template))])
    win.dropEvent(QDropEvent(QPoint(5, 5), _Qt.DropAction.CopyAction, md, _Qt.MouseButton.LeftButton, _Qt.KeyboardModifier.NoModifier))
    qtbot.waitUntil(lambda: win.session.imported is not None and not win.busy, timeout=30000)
    assert len(win.session.imported.employees) == 28


def test_overview_has_no_team_shift_table_and_keeps_the_charts(win, qtbot, template):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    win.goto(0)
    ov = win.p_overview
    assert not hasattr(ov, "team_table") and not hasattr(ov, "team_filter")
    tabs = [ov.views.tabText(i) for i in range(ov.views.count())]
    assert tabs == ["Charts", "Coverage heatmap", "Smart Fix", "Workload && fairness"]
    assert ov.views.currentWidget() is ov.tabs and ov.tabs.isVisible()  # the charts fill the width the table used


def test_generate_without_policy_offers_chooser_and_then_generates(win, qtbot, template, monkeypatch):
    """First click on Generate asks for the weekend policy in place, then generates."""
    from shiftsync.domain.policies import FridayMode, WeekendPolicy
    from shiftsync.ui.widgets.policy_dialog import WeekendPolicyDialog
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    win.session.set_policy(SchedulingPolicy())  # nothing chosen
    assert win.session.policy.weekend_policy is None

    def accept(self):
        self.strict.setChecked(True)
        return 1

    monkeypatch.setattr(WeekendPolicyDialog, "exec", accept)
    win.generate()
    qtbot.waitUntil(lambda: win.session.roster is not None and not win.busy, timeout=60000)
    p = win.session.policy
    assert p.weekend_policy == WeekendPolicy.STRICT_CALENDAR and p.friday_mode == FridayMode.ALTERNATE
    assert win.session.result.ok and not win.errors


def test_policy_chosen_in_settings_widgets_generates(win, qtbot, template):
    """Regression: combo-box data comes back as plain str; the policy must still be real enums (worker crashed)."""
    from shiftsync.domain.policies import (
        AnchorStrategy,
        FridayMode,
        PoolBy,
        RotationMode,
        Strategy,
        WeekendPolicy,
    )
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    sp = win.p_settings
    sp.weekend.setCurrentIndex(sp.weekend.findData(WeekendPolicy.STRICT_CALENDAR))
    sp.friday.setCurrentIndex(sp.friday.findData(FridayMode.ALTERNATE))
    p = win.session.policy
    assert isinstance(p.anchor_strategy, AnchorStrategy) and isinstance(p.pool_by, PoolBy)
    assert isinstance(p.rotation_mode, RotationMode) and isinstance(p.strategy, Strategy)
    win.generate()
    qtbot.waitUntil(lambda: win.session.roster is not None and not win.busy, timeout=60000)
    assert win.session.result.ok and not win.errors


def test_adjustment_flow_team_then_employee_then_leave_and_fixed_shift(win, qtbot, template, monkeypatch):
    from datetime import date

    from PySide6.QtCore import QDate

    from shiftsync.domain.shift import Shift
    from shiftsync.ui.widgets.adjust_dialog import EmployeeAdjustDialog
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    assert not win.session.is_stale
    with_leave_before = sum(1 for x in win.session.imported.employees if x.leave_dates)  # the template has one planned leave

    dlg = EmployeeAdjustDialog(win)
    qtbot.addWidget(dlg)
    assert dlg.stack.currentIndex() == dlg.PAGE_TEAMS and "Choose a team" in dlg.crumb.text()
    assert dlg.teams.count() == 4
    support = next(i for i in range(dlg.teams.count()) if dlg.teams.item(i).data(Qt.ItemDataRole.UserRole) == "Support")
    dlg.teams.setCurrentRow(support)
    dlg._open_team(dlg.teams.currentItem())
    assert dlg.stack.currentIndex() == dlg.PAGE_PEOPLE and {dlg.people.item(r, 0).text()[:3] for r in range(dlg.people.rowCount())} == {"EMP"}
    n_support = dlg.people.rowCount()
    assert 0 < n_support < 28
    dlg._open_person(0)
    assert dlg.stack.currentIndex() == dlg.PAGE_PERSON
    emp_id = dlg.emp_id
    dlg.fixed.setCurrentIndex(dlg.fixed.findData("S1"))
    dlg.l_from.setDate(QDate(2026, 12, 14))
    dlg.l_to.setDate(QDate(2026, 12, 16))
    dlg._add_leave()
    assert dlg.leave_list.count() == 1
    dlg._save_person()
    assert dlg.stack.currentIndex() == dlg.PAGE_PEOPLE  # back to the team's people
    e = next(x for x in win.session.imported.employees if x.employee_id == emp_id)
    assert e.fixed_shift == Shift.S1 and e.leave_dates == {date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16)}
    assert win.session.is_stale  # existing roster no longer matches
    # other people untouched
    assert sum(1 for x in win.session.imported.employees if x.leave_dates) == with_leave_before + 1
    # remove a leave range again
    dlg._open_person(0)
    dlg.leave_list.setCurrentRow(0)
    dlg.leave_list.item(0).setSelected(True)
    dlg._remove_leave()
    assert dlg.leave_list.count() == 0
    dlg._back()
    dlg._back()
    assert dlg.stack.currentIndex() == dlg.PAGE_TEAMS

    generate(win, qtbot)
    r = win.session.roster
    assert win.session.result.ok and not win.session.is_stale
    weeks = set(analytics_weeks(r, emp_id).values())
    assert weeks == {Shift.S1}


def analytics_weeks(r, eid):
    from shiftsync.services import analytics
    return analytics.observed_week_shifts(r, eid)


def test_leave_applied_through_dialog_shows_lv_in_roster(win, qtbot, template):
    from datetime import date

    from PySide6.QtCore import QDate

    from shiftsync.ui.widgets.adjust_dialog import EmployeeAdjustDialog
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    dlg = EmployeeAdjustDialog(win)
    qtbot.addWidget(dlg)
    dlg._open_team(dlg.teams.item(0))
    dlg._open_person(0)
    eid = dlg.emp_id
    dlg.l_from.setDate(QDate(2026, 12, 8))
    dlg.l_to.setDate(QDate(2026, 12, 9))
    dlg._add_leave()
    dlg._save_person()
    generate(win, qtbot)
    r = win.session.roster
    assert r.code(eid, date(2026, 12, 8)) == "LV" and r.code(eid, date(2026, 12, 9)) == "LV"


def test_new_roster_menu_new_file_generates_a_second_roster(win, qtbot, template, monkeypatch):
    """New Roster > Generate Using a New Excel File: pick, import and generate; the first roster is offered for saving."""
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    win.session.unsaved = False  # already saved
    first = win.session.roster
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(template), "")))
    win.act_newfile.trigger()
    qtbot.waitUntil(lambda: not win.busy and win.session.roster is not None and win.session.roster is not first, timeout=90000)
    assert win.session.result.ok and win.session.roster_state == "generated"
    assert (win.session.year, win.session.month) == (2026, 12)  # generated for the selected month


def test_new_roster_with_unsaved_roster_asks_before_discarding(win, qtbot, template, monkeypatch):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    assert win.session.has_unsaved_roster
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(template), "")))
    monkeypatch.setattr(win, "confirm_discard", lambda: False)  # user cancels
    first = win.session.roster
    win.act_newfile.trigger()
    win.act_next.trigger()
    assert win.session.imported is not None and win.session.roster is first and not win.busy


def test_overview_is_one_screen_with_hours_and_no_page_scroll(win, qtbot, template):
    from PySide6.QtWidgets import QScrollArea
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    generate(win, qtbot)  # default policy: roster-date weekend, no prompt
    assert win.session.result.ok and win.session.policy.weekend_policy == WeekendPolicy.ROSTER_DATE
    win.goto(0)
    ov = win.p_overview
    assert not ov.findChildren(QScrollArea)  # the page itself never scrolls vertically
    assert ov.cards["hours"].value.text() != "N/A"
    # nobody is planned beyond 23 weekdays x 9.25 h = 212.75 h (leave / part-month rows are lower)
    from shiftsync.services import analytics
    r = win.session.roster
    hrs = [analytics.employee_totals(r, e.employee_id).hours for e in r.employees]
    assert hrs and max(hrs) == 212.75 and all(h % 9.25 == 0 for h in hrs)
    # roster inspector and grid carry the same hours
    win.goto(1)
    model = win.p_roster.model
    assert model.headerData(model.columnCount() - 1, Qt.Orientation.Horizontal) == "Hours"


def test_button_roles_have_distinct_styles_in_both_themes():
    """Every colour role has hover/pressed/disabled rules and the KPI tones map to real colours (design refresh 3.1.1)."""
    for t in (theme.LIGHT, theme.DARK):
        css = theme.qss(t)
        for role in ("primary", "secondary", "info", "success", "warn", "danger"):
            assert f"QPushButton#{role}:hover" in css and f"QPushButton#{role}:pressed" in css
            assert f"QPushButton#{role}:disabled" in css
        for tone in theme.KPI_TONES:
            assert f'QFrame#kpi[tone="{tone}"]' in css
        solids = {r.solid for r in (theme._ROLES_DARK if t.name == "dark" else theme._ROLES_LIGHT).values()}
        assert len(solids) == 5  # five different colours, not one accent everywhere


def test_roster_legend_uses_grid_colours(win, qtbot, template):
    load(win, qtbot, template)
    chips = win.p_roster._legend_chips
    assert [c for _, c in chips] == ["S1", "S2", "S3", "WO", "LV"]
    win.p_roster._paint_legend()
    bg, _fg = theme.tokens().cells["S2"]
    assert bg in chips[1][0].styleSheet()


def test_brand_name_logo_and_hover_rules(win):
    """The visible name comes from APP_NAME; the logo draws; only clickable KPI cards get a hover highlight."""
    from shiftsync import APP_NAME
    from shiftsync.ui.icons import logo_icon
    assert APP_NAME in win.windowTitle() and APP_NAME == "ShiftFlow"
    assert not logo_icon(34).pixmap(34, 34).isNull()
    css = theme.qss(theme.LIGHT)
    assert '[drill="true"]:hover' in css and "QListWidget::item:hover" in css
    card = win.p_overview.cards["employees"]
    assert card.property("drill") in (None, "false") and card.property("tone") == "teal"
    card.set_drill(True, "x")
    assert card.property("drill") == "true"
