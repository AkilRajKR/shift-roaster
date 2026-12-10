"""v3.0 GUI behaviour: three-action flow, drill-down, heatmap, Smart Fix, bulk edit, undo/redo, exports, next month."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QTableWidgetItem

from shiftsync.domain.shift import LV
from shiftsync.services import analytics, insights
from shiftsync.ui.widgets.insight_views import DrillDialog
from tests.gui.test_gui import generate, load, set_policy


@pytest.fixture
def ready(win, qtbot, template):
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    generate(win, qtbot)  # default policy: no prompt needed
    assert win.session.result.ok
    return win


def no_dialogs(monkeypatch):
    for n in ("critical", "information", "warning"):
        monkeypatch.setattr(QMessageBox, n, staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))


def test_three_action_flow_and_prominent_download(win, qtbot, template, tmp_path, monkeypatch):
    assert not win.btn_export.isVisible() and not win.btn_newroster.isVisible()
    load(win, qtbot, template)  # 1 upload
    win.session.set_month(2026, 12)
    generate(win, qtbot)  # 2 generate
    assert win.stack.currentIndex() == 0 and win.btn_export.isEnabled()
    out = tmp_path / "r.xlsx"
    monkeypatch.setattr(win, "_ask_save", lambda *a, **k: (str(out), False))
    monkeypatch.setattr(win, "confirm", lambda *a, **k: True)
    win.export_acts["roster"].trigger()  # 3 download (Export > Monthly Roster)
    qtbot.waitUntil(lambda: not win.busy, timeout=60000)
    assert out.exists()


def test_drag_and_drop_loads_workbook(win, qtbot, template):
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(template))])
    ev = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, md, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    win.dragEnterEvent(ev)
    assert ev.isAccepted()
    win.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, md, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    qtbot.waitUntil(lambda: not win.busy and win.session.imported is not None, timeout=30000)
    assert len(win.session.imported.employees) == 28


def test_import_summary_and_validation_report_are_shown(win, qtbot, template, monkeypatch):
    load(win, qtbot, template)
    ov = win.p_overview
    imp = win.session.imported
    assert f"<b>{len(imp.employees)}</b> valid" in ov.ready_summary.text() and "locations" in ov.ready_summary.text()
    seen = {}
    monkeypatch.setattr(DrillDialog, "exec", lambda self: seen.update(rows=self.table.rowCount(), title=self.windowTitle()))
    ov.btn_ready_report.click()
    assert seen["rows"] == len(imp.issues) and "validation" in seen["title"].lower()


def test_kpi_cards_drill_down(ready, monkeypatch):
    ov = ready.p_overview
    seen = {}
    monkeypatch.setattr(DrillDialog, "exec", lambda self: seen.update(title=self.windowTitle(), rows=self.table.rowCount()))
    k = insights.kpis(ready.session.roster, ready.session.result.report)
    assert ov.cards["leave"].value.text() == k["leave"].value
    ov.cards["leave"].clicked.emit()
    assert seen["rows"] == len(k["leave"].rows)
    ov.cards["employees"].clicked.emit()
    assert seen["rows"] == len(k["employees"].rows)
    assert ov.cards["leave"].focusPolicy() == Qt.FocusPolicy.StrongFocus  # keyboard reachable


def test_heatmap_cell_click_shows_requirement_and_actions(ready, qtbot):
    ov = ready.p_overview
    ov.views.setCurrentIndex(1)
    hm = ov.heat
    assert hm.table.rowCount() > 0 and hm.cells
    (row, col), cell = next(iter(hm.cells.items()))
    hm.table.setCurrentCell(row, col)
    txt = hm.detail.text()
    assert cell.team in txt and cell.shift in txt
    if cell.required is not None:
        assert "Required" in txt and "assigned" in txt
    # weekend cells have no requirement: the heatmap says so instead of assuming one
    hm.level.setCurrentIndex(1)
    grey = [(k, c) for k, c in hm.cells.items() if c.required is None]
    assert grey
    hm.table.setCurrentCell(*grey[0][0])
    assert "cannot be evaluated" in hm.detail.text()


def _shortage_roster(win, qtbot, template):
    """Generate with head-count targets, then create a shortage by adding leave in place; returns the Smart Fix view."""
    from shiftsync.domain.policies import CoverageRule, CoverageTable
    from shiftsync.services import ops
    from shiftsync.services.session import default_policy
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    imp = win.session.imported
    win.session.set_policy(default_policy())  # team pools (the sample workbook's own policy pools per team+location)
    imp.coverage = CoverageTable(tuple(CoverageRule(t, None, target=(2, 2, 2)) for t in sorted({e.team for e in imp.employees})))
    generate(win, qtbot)
    r = win.session.roster
    mon = date(2026, 12, 7)
    for e in r.employees:
        cand, rep = ops.apply_leave(r, [e.employee_id], [mon, mon + timedelta(days=1)])
        if cand is not None and rep.total_soft_gap_units > win.session.result.report.total_soft_gap_units:
            win.session.apply_leave([e.employee_id], [mon, mon + timedelta(days=1)])
            break
    win.refresh_all()
    ov = win.p_overview
    ov.views.setCurrentIndex(2)
    qtbot.waitUntil(lambda: not win.busy and "fix" in win.session._cache, timeout=60000)
    assert ov.fix.recs, ov.fix.info.text()
    return ov.fix


def test_smart_fix_tab_computes_in_background_and_applies_all(win, qtbot, template):
    fx = _shortage_roster(win, qtbot, template)
    before = win.session.result.report.total_soft_gap_units
    assert fx.btn_all.isEnabled() and str(len(fx.recs)) in fx.btn_all.text()
    fx.btn_all.click()
    assert win.busy  # applied in the background: the window never freezes
    qtbot.waitUntil(lambda: not win.busy and fx._notice is not None, timeout=60000)
    assert win.session.result.report.ok and win.session.result.report.total_soft_gap_units < before
    assert win.session.can_undo
    assert fx.banner.msg.text().startswith("Applied") and win.lbl_status.text().startswith("Applied")  # visible confirmation


def test_smart_fix_apply_ticked_from_a_ticked_box(win, qtbot, template):
    fx = _shortage_roster(win, qtbot, template)
    before = win.session.result.report.total_soft_gap_units
    fx.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
    assert "(1)" in fx.btn_sel.text()
    fx.btn_sel.click()
    qtbot.waitUntil(lambda: not win.busy and fx._notice is not None, timeout=60000)
    assert win.session.result.report.ok and win.session.result.report.total_soft_gap_units < before
    assert fx.banner.msg.text().startswith("Applied 1 change(s)")


def test_smart_fix_apply_ticked_falls_back_to_the_selected_row(win, qtbot, template, monkeypatch):
    fx = _shortage_roster(win, qtbot, template)
    shown = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: shown.append(a[2])))
    fx.btn_sel.click()  # nothing ticked and nothing selected: it explains instead of doing nothing
    assert shown and "Tick" in shown[0] and not win.busy
    before = win.session.result.report.total_soft_gap_units
    fx.table.selectRow(0)
    fx.btn_sel.click()
    qtbot.waitUntil(lambda: not win.busy and fx._notice is not None, timeout=60000)
    assert win.session.result.report.total_soft_gap_units < before


def test_smart_fix_and_fairness_tables_scroll_sideways_instead_of_cutting_text(win, qtbot, template):
    from PySide6.QtWidgets import QAbstractItemView
    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    generate(win, qtbot)
    for view in (win.p_overview.fix, win.p_overview.fair):
        t = view.table
        assert t.horizontalScrollMode() == QAbstractItemView.ScrollMode.ScrollPerPixel
        assert not t.horizontalHeader().stretchLastSection()
    t = win.p_overview.fix.table
    win.resize(900, 700)
    win.show()
    qtbot.waitExposed(win)
    win.p_overview.views.setCurrentIndex(2)
    qtbot.waitUntil(lambda: not win.busy, timeout=30000)
    t.setRowCount(1)  # one wide row, as a real recommendation's explanation is
    t.setItem(0, 6, QTableWidgetItem("long explanation " * 30))
    t.resizeColumnsToContents()
    qtbot.wait(50)
    assert t.horizontalScrollBar().maximum() > 0


def test_roster_right_click_edit_undo_redo_and_context_preserved(ready, monkeypatch):
    no_dialogs(monkeypatch)
    ready.goto(1)
    pg = ready.p_roster
    pg.f_team.setCurrentIndex(1)
    team = pg.f_team.currentData()
    pg._filters_changed()
    s = ready.session
    ix = pg.proxy.index(0, 4 + 9)  # a Thursday cell
    pg.view.setCurrentIndex(ix)
    cells = pg.selected_cells()
    assert len(cells) == 1
    eid, d = cells[0]
    before = s.roster
    ok = pg.set_selected_leave(False)
    assert ok, "a single leave day on a working day is valid"
    assert s.roster.code(eid, d) == LV and s.can_undo
    pg.undo()
    assert s.roster.code(eid, d) == before.code(eid, d) and s.can_redo
    pg.redo()
    assert s.roster.code(eid, d) == LV
    assert pg.f_team.currentData() == team  # filter survives roster replacement
    assert pg.btn_undo.isEnabled()


def test_invalid_edit_is_refused_with_the_rule_and_changes_nothing(ready, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: shown.append(a[2]) or QMessageBox.StandardButton.Ok))
    ready.goto(1)
    pg = ready.p_roster
    s = ready.session
    row = next(i for i in range(pg.proxy.rowCount())
               if pg.model.employee_at(pg.proxy.mapToSource(pg.proxy.index(i, 0)).row()).employee_id == "EMP006")
    pg.view.setCurrentIndex(pg.proxy.index(row, 4 + 8))
    cur = s.roster.code("EMP006", pg.selected_cells()[0][1])
    wrong = "S2" if cur != "S2" else "S3"
    before = s.roster
    assert pg.set_selected_shift(wrong) is False  # EMP006 is restricted to other shifts
    assert s.roster is before and not s.can_undo and shown and "scheduling rule" in shown[0]
    assert s.result.report.ok


def test_bulk_edit_applies_atomically_and_is_one_undo_step(ready, monkeypatch):
    from shiftsync.services import ops
    no_dialogs(monkeypatch)
    ready.goto(1)
    pg = ready.p_roster
    s = ready.session
    r = s.roster
    # find two people and a target shift for the same week that the validator accepts
    mon = date(2026, 12, 14)
    pick = None
    for sh in ("S1", "S2", "S3"):
        ids = [e.employee_id for e in r.employees if sh in {x.value for x in e.eligible_shifts}
               and analytics.observed_week_shifts(r, e.employee_id).get(mon) is not None
               and analytics.observed_week_shifts(r, e.employee_id)[mon].value != sh]
        for i in range(len(ids) - 1):
            cand, _ = ops.apply_changes(r, [(ids[i], mon, insights.Shift(sh)), (ids[i + 1], mon, insights.Shift(sh))], "t")
            if cand is not None:
                pick = (sh, ids[i], ids[i + 1])
                break
        if pick:
            break
    assert pick, "the sample roster must allow at least one valid two-person change"
    sh, a, b = pick
    sel = pg.view.selectionModel()
    from PySide6.QtCore import QItemSelectionModel
    for eid in (a, b):
        row = next(i for i in range(pg.proxy.rowCount())
                   if pg.model.employee_at(pg.proxy.mapToSource(pg.proxy.index(i, 0)).row()).employee_id == eid)
        col = 4 + (mon - r.info.first).days
        sel.select(pg.proxy.index(row, col), QItemSelectionModel.SelectionFlag.Select)
    assert {e for e, _ in pg.selected_cells()} == {a, b}
    assert pg.set_selected_shift(sh, "bulk test") is True
    for eid in (a, b):
        assert analytics.observed_week_shifts(s.roster, eid)[mon].value == sh
    assert len(s.roster.overrides) == 2 and s.result.report.ok
    pg.undo()  # one undo reverts the whole bulk change
    assert s.roster is r and not s.can_undo


def test_copy_paste_block(ready, monkeypatch):
    no_dialogs(monkeypatch)
    ready.goto(1)
    pg = ready.p_roster
    s = ready.session
    pg.view.setCurrentIndex(pg.proxy.index(0, 4 + 8))
    pg.copy_cells()
    eid0, d0 = pg.selected_cells()[0]
    assert QApplication.clipboard().text().strip() == s.roster.code(eid0, d0)
    QApplication.clipboard().setText("LV")
    pg.view.setCurrentIndex(pg.proxy.index(1, 4 + 9))  # a Thursday: a single leave day keeps rotation intact
    eid, d = pg.selected_cells()[0]
    assert d.weekday() == 3
    pg.paste_cells()
    assert s.roster.code(eid, d) == LV and s.can_undo


def test_leave_dialog_apply_and_unrelated_team_untouched(ready, monkeypatch):
    no_dialogs(monkeypatch)
    from shiftsync.ui.widgets.ops_dialogs import LeaveDialog
    s = ready.session
    r0 = s.roster
    emp = r0.employees[0]
    day = next(d for d in r0.dates if d.weekday() == 2)
    dlg = LeaveDialog(ready, s, [emp.employee_id])
    assert dlg.ids() == [emp.employee_id]
    dlg.search.setText(emp.name)
    assert any(not dlg.list.item(i).isHidden() for i in range(dlg.list.count()))
    from PySide6.QtCore import QDate
    dlg.d1.setDate(QDate(day.year, day.month, day.day))
    dlg.d2.setDate(QDate(day.year, day.month, day.day))
    dlg.preview()
    assert dlg.impact.text() and dlg.dates() == [day]
    out = s.apply_leave_smart(dlg.ids(), dlg.dates())
    assert out.ok and s.roster.code(emp.employee_id, day) == LV
    others = [e.employee_id for e in r0.employees if e.team != emp.team]
    assert all(s.roster.codes[i] == r0.codes[i] for i in others)
    assert not s.is_stale


def test_next_month_one_action(ready, monkeypatch):
    s = ready.session
    monkeypatch.setattr(ready, "confirm", lambda *a, **k: True)
    monkeypatch.setattr(ready, "confirm_discard", lambda: True)
    assert ready.act_next.isEnabled()
    ready.act_next.trigger()  # New Roster > Generate for Next Month: prepares and generates
    assert (s.year, s.month) == (2027, 1)
    assert len(s.imported.history) == len(s.imported.employees)
    import time
    t0 = time.time()
    while (ready.busy or s.roster is None) and time.time() - t0 < 90:
        QApplication.processEvents()
        time.sleep(0.02)
    assert s.roster is not None and s.roster.info.month == 1 and s.roster_state == "generated"


def test_friendly_errors_are_plain_language(tmp_path):
    from shiftsync.services.errors import friendly, log_exception
    assert "missing the Employee ID column" in friendly(KeyError("Employee_ID"))
    assert "not allowed" in friendly(PermissionError("secret path /x/y"))
    assert "not a valid Excel" in friendly(__import__("zipfile").BadZipFile("File is not a zip file"))
    assert "KeyError" not in friendly(KeyError("x")) and "Traceback" not in friendly(RuntimeError("boom"))
    log = tmp_path / "d.log"
    try:
        raise ValueError("Asha Kumar E0042")
    except ValueError as exc:
        log_exception(exc, log)
    txt = log.read_text()
    assert "ValueError" in txt and "Asha" not in txt and "E0042" not in txt  # no employee data in the log
    _ = analytics


def test_whatif_dialog_runs_on_copy_and_applies_only_on_request(ready, qtbot, monkeypatch):
    from PySide6.QtCore import QDate

    from shiftsync.ui.widgets.ops_dialogs import WhatIfDialog
    s = ready.session
    before = s.roster
    dlg = WhatIfDialog(ready, ready)
    dlg.kind.setCurrentIndex(0)  # extra leave
    dlg.list.item(0).setSelected(True)
    d = next(x for x in before.dates if x.weekday() == 2)
    dlg.d1.setDate(QDate(d.year, d.month, d.day))
    dlg.d2.setDate(QDate(d.year, d.month, d.day))
    dlg.run()
    qtbot.waitUntil(lambda: not ready.busy and dlg.result is not None, timeout=60000)
    assert dlg.result.ok and "Shortage units" in dlg.out.text()
    assert s.roster is before  # nothing applied yet
    assert dlg.btn_apply.isEnabled() and dlg.btn_detail.isEnabled()
    monkeypatch.setattr(WhatIfDialog, "exec", lambda self: (setattr(self, "result", dlg.result), 1)[1])
    ready.p_overview.open_whatif()
    assert s.roster is dlg.result.roster and s.can_undo and not s.is_stale
    assert s.undo() and s.roster is before
