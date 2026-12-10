from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...domain.shift import SHIFT_DEFS, WORK_CODES, Shift, get_tz, interval_for
from ...services import analytics, ops
from ...services.export import export_report, export_selection
from ...services.generate import apply_override
from .. import theme
from ..models.roster_model import N_FIXED, RosterFilterProxy, RosterTableModel, SummaryModel
from ..widgets.cards import Banner
from ..widgets.frozen_table import FrozenTableView, ShiftCellDelegate
from ..widgets.ops_dialogs import EditSelectedDialog, LeaveDialog
from ..workers.workers import CallWorker

DATE_COL_W = 44
FIXED_W = (92, 128, 98, 84)


EDIT_REASON = "Manual adjustment (roster grid)"


class RosterPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 14)
        lay.setSpacing(8)
        top = QHBoxLayout()
        h = QLabel("Monthly Roster")
        h.setObjectName("h1")
        top.addWidget(h)
        top.addStretch(1)
        self.btn_export = QPushButton("Download Excel...")
        self.btn_export.setObjectName("success")
        self.btn_export.clicked.connect(self.win.export_roster)
        self.btn_diag = QPushButton("Diagnostics...")
        self.btn_diag.setObjectName("danger")
        self.btn_diag.clicked.connect(self.win.export_diagnostics)
        self.btn_cov = QPushButton("Coverage details")
        self.btn_cov.setObjectName("info")
        self.btn_cov.setToolTip("Head-count per day and shift, soft target gaps, rotation exceptions and validation messages")
        self.btn_cov.clicked.connect(lambda: self.win.goto(2))
        self.btn_undo = QPushButton("Undo")
        self.btn_redo = QPushButton("Redo")
        self.btn_undo.setToolTip("Restore the roster as it was before the last change (Ctrl+Z)")
        self.btn_redo.setToolTip("Re-apply the change you just undid (Ctrl+Y)")
        self.btn_edit = QPushButton("Edit selected...")
        self.btn_edit.setObjectName("secondary")
        self.btn_edit.setToolTip("Set the shift of the selected people / weeks (or right-click a cell)")
        self.btn_leave = QPushButton("Leave...")
        self.btn_leave.setObjectName("warn")
        self.btn_leave.setToolTip("Search people, pick dates, preview the coverage impact, apply leave")
        self.btn_more = QPushButton("More exports")
        self.btn_more.setToolTip("Filtered employees, workforce summary, coverage report, exceptions report")
        for b in (self.btn_undo, self.btn_redo, self.btn_edit, self.btn_leave):
            top.addWidget(b)
        top.addSpacing(10)
        top.addWidget(self.btn_cov)
        top.addWidget(self.btn_more)
        top.addWidget(self.btn_diag)
        top.addWidget(self.btn_export)
        lay.addLayout(top)
        self.banner = Banner()
        lay.addWidget(self.banner)

        bar = QHBoxLayout()
        self.f_team = QComboBox()
        self.f_loc = QComboBox()
        self.f_shift = QComboBox()
        for code, txt in (("", "Any shift"), ("S1", "Has S1"), ("S2", "Has S2"), ("S3", "Has S3"), ("S2A", "Has S2A"),
                          ("LV", "Has leave"), ("XO", "Has XO")):
            self.f_shift.addItem(txt, code)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search employee, ID, team...")
        self.search.setClearButtonEnabled(True)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(150)  # debounce: filter once typing pauses
        self.view_mode = QComboBox()
        self.view_mode.addItem("Month view", None)
        self.btn_collapse = QPushButton("Groups")
        self.btn_collapse.setToolTip("Expand/collapse team groups")
        for w, name in ((self.f_team, "Team filter"), (self.f_loc, "Location filter"), (self.f_shift, "Shift filter"),
                        (self.search, "Employee search"), (self.view_mode, "View mode")):
            w.setAccessibleName(name)
        bar.addWidget(QLabel("Team"))
        bar.addWidget(self.f_team)
        bar.addWidget(QLabel("Location"))
        bar.addWidget(self.f_loc)
        bar.addWidget(self.f_shift)
        bar.addWidget(self.search, 1)
        bar.addWidget(self.view_mode)
        bar.addWidget(self.btn_collapse)
        lay.addLayout(bar)

        self.model = RosterTableModel(self)
        self.proxy = RosterFilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.view = FrozenTableView(N_FIXED)
        self.view.setModel(self.proxy)
        self.view.setItemDelegate(ShiftCellDelegate(self.view))
        self.view.frozen_view().setItemDelegate(ShiftCellDelegate(self.view))
        self.view.horizontalHeader().setFixedHeight(40)
        self.view.frozen_view().horizontalHeader().setFixedHeight(40)
        self.view.horizontalHeader().setSortIndicatorShown(True)
        self.view.horizontalHeader().setSectionsClickable(True)
        self.view.setAccessibleName("Roster grid")
        self.view.frozen_view().horizontalHeader().sectionClicked.connect(self._sort_fixed)
        self.view.horizontalHeader().sectionClicked.connect(self._sort_any)
        self.view.selectionModel().currentChanged.connect(self._current_changed)

        self.summary_model = SummaryModel(self)
        self.summary = FrozenTableView(N_FIXED)
        self.summary.setModel(self.summary_model)
        self.summary.horizontalHeader().hide()
        self.summary.frozen_view().horizontalHeader().hide()
        self.summary.setMaximumHeight(4 * 26 + 6)
        self.summary.setMinimumHeight(4 * 26 + 6)
        self.summary.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.summary.setSelectionMode(QTableView.SelectionMode.NoSelection)
        self.view.horizontalScrollBar().valueChanged.connect(self.summary.horizontalScrollBar().setValue)
        self.summary.setAccessibleName("Daily head-count summary")

        self.inspector = _Inspector(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)
        ll.addWidget(self.view, 1)
        ll.addWidget(self.summary)
        self.note = QLabel()
        self.note.setObjectName("muted")
        self.legend = QHBoxLayout()
        self.legend.setSpacing(6)
        self._legend_chips: list[tuple[QLabel, str]] = []
        for code, text in (("S1", "S1 General"), ("S2", "S2 Evening"), ("S3", "S3 Night"),
                           ("WO", "Weekly off"), ("LV", "Leave")):
            chip = QLabel(text)
            chip.setObjectName("legendChip")
            self._legend_chips.append((chip, code))
            self.legend.addWidget(chip)
        self.legend.addStretch(1)
        self.legend.addWidget(self.note)
        ll.addLayout(self.legend)
        split.addWidget(left)
        split.addWidget(self.inspector)
        split.setStretchFactor(0, 4)
        split.setSizes([1000, 230])
        lay.addWidget(split, 1)

        self._groups_menu_items: list[tuple[str, str]] = []
        self.f_team.currentIndexChanged.connect(self._filters_changed)
        self.f_loc.currentIndexChanged.connect(self._filters_changed)
        self.f_shift.currentIndexChanged.connect(self._filters_changed)
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        self._search_timer.timeout.connect(self._filters_changed)
        self.view_mode.currentIndexChanged.connect(self._view_mode_changed)
        self.btn_collapse.clicked.connect(self._groups_dialog)
        self._loading = False
        self._sort_col, self._sort_order = -1, Qt.SortOrder.AscendingOrder
        self._init_editing()

    # --------------------------------------------------------------- sorting
    def _sort_fixed(self, col: int) -> None:
        self._toggle_sort(col)

    def _sort_any(self, col: int) -> None:
        self._toggle_sort(col)

    def _toggle_sort(self, col: int) -> None:
        if col == self._sort_col:
            if self._sort_order == Qt.SortOrder.AscendingOrder:
                self._sort_order = Qt.SortOrder.DescendingOrder
            else:  # third click restores the original grouped order
                self._sort_col, self._sort_order = -1, Qt.SortOrder.AscendingOrder
                self.proxy.sort(-1)
                self.view.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
                self._update_summary()
                return
        else:
            self._sort_col, self._sort_order = col, Qt.SortOrder.AscendingOrder
        self.proxy.sort(col, self._sort_order)
        self.view.horizontalHeader().setSortIndicator(col, self._sort_order)
        self._update_summary()

    # ------------------------------------------------------------------ data
    def refresh(self) -> None:
        s = self.win.session
        r = s.roster
        self._loading = True
        if self.model.roster is not r:
            self.model.set_roster(r)
            self._sort_col = -1
            self.proxy.sort(-1)
            self._setup_columns()
            self._fill_filters()
        else:
            self.model.refresh_theme()
        self.view.refresh_style()
        self.summary.refresh_style()
        self._loading = False
        self._banner()
        self.btn_export.setEnabled(s.can_export)
        has = s.roster is not None
        self.btn_undo.setEnabled(s.can_undo)
        self.btn_redo.setEnabled(s.can_redo)
        for b in (self.btn_edit, self.btn_leave, self.btn_more):
            b.setEnabled(has)
        self.btn_diag.setEnabled(bool(s.result and s.result.status != "OK" or (s.result and s.result.report and not s.result.report.ok)))
        self._update_summary()
        self._note()
        self._paint_legend()

    def _paint_legend(self) -> None:
        """Legend chips use the same colours as the grid cells, so they follow the active theme."""
        cells = theme.tokens().cells
        for chip, code in self._legend_chips:
            bg, fg = cells[code]
            chip.setStyleSheet(f"QLabel#legendChip {{ background:{bg}; color:{fg}; }}")

    def _setup_columns(self) -> None:
        r = self.model.roster
        if not r:
            return
        for c, w in enumerate(FIXED_W):
            self.view.setColumnWidth(c, w)
            self.summary.setColumnWidth(c, w)
        n = r.info.days
        for c in range(N_FIXED, N_FIXED + n):
            self.view.setColumnWidth(c, DATE_COL_W)
            self.summary.setColumnWidth(c, DATE_COL_W)
        for c in range(N_FIXED + n, self.model.columnCount()):
            self.view.setColumnWidth(c, 50)
            self.summary.setColumnWidth(c, 50)
        self.view.frozen_view().setFixedHeight(self.view.height())
        self.view_mode.blockSignals(True)
        self.view_mode.clear()
        self.view_mode.addItem("Month view", None)
        for w in r.info.weeks:
            self.view_mode.addItem(f"Week of {w.monday:%d %b} ({len(w.dates)}d)", w.monday)
        self.view_mode.blockSignals(False)
        self._view_mode_changed()

    def _fill_filters(self) -> None:
        r = self.model.roster
        keep = {cb: cb.currentData() for cb in (self.f_team, self.f_loc)}
        for cb, vals, lab in ((self.f_team, sorted({e.team for e in r.employees}) if r else [], "All teams"),
                              (self.f_loc, sorted({e.location for e in r.employees}) if r else [], "All locations")):
            cb.blockSignals(True)
            cb.clear()
            cb.addItem(lab, "")
            for v in vals:
                cb.addItem(v, v)
            i = cb.findData(keep[cb])
            cb.setCurrentIndex(max(i, 0))  # keep the user's filter when the roster is edited or regenerated
            cb.blockSignals(False)
        self.proxy.set_filters(self.f_team.currentData() or "", self.f_loc.currentData() or "",
                               self.f_shift.currentData() or "", self.search.text())
        self.proxy.set_collapsed(set())

    def _filters_changed(self) -> None:
        if self._loading:
            return
        self.proxy.set_filters(self.f_team.currentData() or "", self.f_loc.currentData() or "",
                               self.f_shift.currentData() or "", self.search.text())
        self._update_summary()
        self._note()

    def _view_mode_changed(self) -> None:
        r = self.model.roster
        if not r:
            return
        monday = self.view_mode.currentData()
        n = r.info.days
        lo, hi = N_FIXED, N_FIXED + n - 1
        if monday is not None:
            idx = [N_FIXED + i for i, d in enumerate(r.dates) if d - timedelta(days=d.weekday()) == monday]
            lo, hi = idx[0], idx[-1]
        self.view.set_date_columns_hidden(N_FIXED, N_FIXED + n - 1, lo, hi)
        self.summary.set_date_columns_hidden(N_FIXED, N_FIXED + n - 1, lo, hi)
        self._note()

    def _update_summary(self) -> None:
        r = self.model.roster
        self.summary_model.set_data(r, self.proxy.visible_employee_ids() if r else [])
        if r:
            for c, w in enumerate(FIXED_W):
                self.summary.setColumnWidth(c, w)
            for c in range(N_FIXED, self.summary_model.columnCount()):
                self.summary.setColumnWidth(c, DATE_COL_W if c < N_FIXED + r.info.days else 50)

    def _note(self) -> None:
        r = self.model.roster
        if not r:
            self.note.setText("")
            return
        vis = self.proxy.rowCount()
        txt = f"Showing {vis} of {len(r.employees)} employees"
        if self.proxy.is_filtered or self.view_mode.currentData() is not None:
            txt += "  -  FILTERED VIEW (exports always contain the full roster)"
        self.note.setText(txt)

    def _banner(self) -> None:
        s = self.win.session
        res = s.result
        if res is None:
            self.banner.show_message("info", "No roster yet. Import a workbook, review Settings, then Generate Roster.")
        elif res.roster is None:
            self.banner.show_message("error", "No valid roster was produced. " + "; ".join(d.message for d in res.diagnostics[:2]))
        elif s.is_stale:
            self.banner.show_message("warn", "STALE: the month or policy changed after generation. Regenerate before exporting.")
        elif res.report and res.report.soft_gaps:
            self.banner.show_message("warn", f"Valid, but {len(res.report.soft_gaps)} soft staffing target gap row(s) "
                                             f"({res.report.total_soft_gap_units} head-count units). Acknowledge before export.")
        else:
            self.banner.show_message("ok", "Roster passed independent validation.")

    def _groups_dialog(self) -> None:
        r = self.model.roster
        if not r:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Expand / collapse groups")
        v = QVBoxLayout(dlg)
        lst = QListWidget()
        keys = sorted({(e.team, e.location) for e in r.employees})
        for t, loc in keys:
            n = sum(1 for e in r.employees if e.team == t and e.location == loc)
            it = QListWidgetItem(f"{t} / {loc}  ({n})")
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Unchecked if (t, loc) in self.proxy.collapsed else Qt.CheckState.Checked)
            it.setData(Qt.ItemDataRole.UserRole, (t, loc))
            lst.addItem(it)
        v.addWidget(QLabel("Checked = expanded"))
        v.addWidget(lst)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        v.addWidget(bb)
        if dlg.exec():
            collapsed = {lst.item(i).data(Qt.ItemDataRole.UserRole) for i in range(lst.count())
                         if lst.item(i).checkState() == Qt.CheckState.Unchecked}
            self.proxy.set_collapsed(collapsed)
            self._update_summary()
            self._note()

    def _current_changed(self, cur, _prev) -> None:
        if not cur.isValid():
            return
        src = self.proxy.mapToSource(cur)
        self.inspector.show_employee(self.model.employee_at(src.row()))


    # ----------------------------------------------------------- editing
    def _init_editing(self) -> None:
        from PySide6.QtGui import QKeySequence, QShortcut
        for v in (self.view, self.view.frozen_view()):
            v.setSelectionMode(QTableView.SelectionMode.ExtendedSelection)
            v.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            v.customContextMenuRequested.connect(self._context_menu)
        self.btn_undo.clicked.connect(self.undo)
        self.btn_redo.clicked.connect(self.redo)
        self.btn_edit.clicked.connect(self.edit_selected)
        self.btn_leave.clicked.connect(self.leave_dialog)
        menu = QMenu(self.btn_more)
        menu.addAction("Filtered employees (current view)...", self.export_filtered)
        menu.addAction("Workforce summary...", lambda: self.export_kind("workforce"))
        menu.addAction("Coverage report...", lambda: self.export_kind("coverage"))
        menu.addAction("Scheduling exceptions...", lambda: self.export_kind("exceptions"))
        self.btn_more.setMenu(menu)
        for keys, fn in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo), ("Ctrl+Shift+Z", self.redo), ("Ctrl+C", self.copy_cells),
                         ("Ctrl+V", self.paste_cells)):
            sc = QShortcut(QKeySequence(keys), self)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            sc.activated.connect(fn)

    def selected_cells(self) -> list[tuple[str, date]]:
        """(employee_id, date) of every selected date cell, in grid order."""
        out = []
        for ix in sorted(self.view.selectionModel().selectedIndexes(), key=lambda i: (i.row(), i.column())):
            src = self.proxy.mapToSource(ix)
            if self.model.is_date_col(src.column()):
                out.append((self.model.employee_at(src.row()).employee_id, self.model.date_of(src.column())))
        return out

    def selected_people(self) -> list[str]:
        seen: dict[str, None] = {}
        for ix in self.view.selectionModel().selectedIndexes():
            seen[self.model.employee_at(self.proxy.mapToSource(ix).row()).employee_id] = None
        return list(seen)

    def _commit(self, *, changes=(), leave_add=None, leave_remove=None, reason: str, what: str) -> bool:
        """Validate and commit an edit; on a rule violation show exactly which rule and change nothing."""
        win = self.win
        s = win.session
        if s.roster is None or win.busy:
            return False
        try:
            cand, rep = s.apply_edit(changes=changes, leave_add=leave_add, leave_remove=leave_remove, reason=reason)
        except ValueError as exc:
            QMessageBox.warning(self, what, str(exc))
            return False
        if cand is None:
            rules = "\n".join(f"- {i.message}" for i in rep.errors[:8])
            QMessageBox.critical(self, f"{what} not applied",
                                 "This change would break a scheduling rule, so nothing was changed:\n\n" + rules
                                 + "\n\nTip: Smart Fix on the Overview suggests changes that keep every rule.")
            return False
        win.lbl_status.setText(f"{what} applied. Ctrl+Z undoes it.")
        win.refresh_all()
        return True

    def _week_changes(self, cells, shift: str):
        changes, _, _ = ops.cells_to_edit(self.model.roster, [(e, d, shift) for e, d in cells])
        return changes

    def set_selected_shift(self, shift: str, reason: str = EDIT_REASON) -> bool:
        cells = self.selected_cells()
        if not cells:
            QMessageBox.information(self, "Edit", "Select one or more roster cells first.")
            return False
        return self._commit(changes=self._week_changes(cells, shift), reason=reason or EDIT_REASON, what="Shift change")

    def set_selected_leave(self, remove: bool = False) -> bool:
        cells = self.selected_cells()
        if not cells:
            QMessageBox.information(self, "Leave", "Select one or more roster cells first.")
            return False
        by: dict[str, set[date]] = {}
        for e, d in cells:
            by.setdefault(e, set()).add(d)
        s = self.win.session
        if remove:
            return self._commit(leave_remove=by, reason=EDIT_REASON, what="Leave removal")
        ids = list(by)
        days = sorted({d for _, d in cells})
        out = s.apply_leave_smart(ids, days)
        self.win.refresh_all()
        if not out.ok:
            QMessageBox.critical(self, "Leave not applied", "Nothing was changed:\n\n" + "\n".join(out.reasons))
            return False
        self.win.lbl_status.setText("Leave applied" + (f" (recalculated team: {', '.join(out.teams)})" if out.teams else "")
                                    + ". Ctrl+Z undoes it.")
        return True

    def edit_selected(self) -> None:
        cells = self.selected_cells()
        if not cells:
            QMessageBox.information(self, "Edit selected", "Select one or more roster cells (or rows) first.")
            return
        n_weeks = len({(e, d - timedelta(days=d.weekday())) for e, d in cells})
        dlg = EditSelectedDialog(self, len({e for e, _ in cells}), n_weeks)
        if dlg.exec():
            shift, reason = dlg.value()
            self.set_selected_shift(shift, reason)

    def leave_dialog(self) -> None:
        s = self.win.session
        if s.roster is None:
            return
        dlg = LeaveDialog(self, s, self.selected_people())
        if not dlg.exec():
            return
        ids, days = dlg.ids(), dlg.dates()
        if not ids:
            QMessageBox.information(self, "Leave", "Select at least one employee.")
            return
        if dlg.remove():
            self._commit(leave_remove={i: set(days) for i in ids}, reason=EDIT_REASON, what="Leave removal")
            return
        out = s.apply_leave_smart(ids, days)
        self.win.refresh_all()
        if not out.ok:
            QMessageBox.critical(self, "Leave not applied", "Nothing was changed:\n\n" + "\n".join(out.reasons))
        else:
            self.win.lbl_status.setText(f"Leave applied for {len(ids)} employee(s)"
                                        + (f"; recalculated team(s): {', '.join(out.teams)}" if out.teams else "")
                                        + ". Ctrl+Z undoes it.")

    def undo(self) -> None:
        if self.win.session.undo():
            self.win.lbl_status.setText("Undone.")
            self.win.refresh_all()

    def redo(self) -> None:
        if self.win.session.redo():
            self.win.lbl_status.setText("Redone.")
            self.win.refresh_all()

    def _context_menu(self, pos) -> None:
        v = self.sender()
        ix = v.indexAt(pos)
        if ix.isValid() and not self.view.selectionModel().isSelected(ix):
            self.view.setCurrentIndex(ix)
        if self.model.roster is None:
            return
        m = QMenu(self)
        for sh in ("S1", "S2", "S3"):
            m.addAction(f"Set week to {sh}", lambda sh=sh: self.set_selected_shift(sh))
        m.addSeparator()
        m.addAction("Mark leave", lambda: self.set_selected_leave(False))
        m.addAction("Remove leave", lambda: self.set_selected_leave(True))
        m.addSeparator()
        m.addAction("Copy", self.copy_cells)
        m.addAction("Paste", self.paste_cells)
        m.exec(v.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------ copy / paste
    def copy_cells(self) -> None:
        idx = sorted(self.view.selectionModel().selectedIndexes(), key=lambda i: (i.row(), i.column()))
        if not idx:
            return
        rows: dict[int, dict[int, str]] = {}
        for ix in idx:
            rows.setdefault(ix.row(), {})[ix.column()] = str(ix.data(Qt.ItemDataRole.DisplayRole) or "")
        cols = sorted({c for r in rows.values() for c in r})
        text = "\n".join("\t".join(rows[r].get(c, "") for c in cols) for r in sorted(rows))
        QApplication.clipboard().setText(text)

    def paste_cells(self) -> None:
        """Paste a block of codes (S1/S2/S3/LV) starting at the current cell. Weekly granularity, validated as one edit."""
        r = self.model.roster
        cur = self.view.currentIndex()
        text = QApplication.clipboard().text()
        if r is None or not cur.isValid() or not text.strip():
            return
        cells = []
        for i, line in enumerate(text.splitlines()):
            for j, code in enumerate(line.split("\t")):
                ix = self.proxy.index(cur.row() + i, cur.column() + j)
                if not ix.isValid():
                    continue
                src = self.proxy.mapToSource(ix)
                if self.model.is_date_col(src.column()) and code.strip():
                    cells.append((self.model.employee_at(src.row()).employee_id, self.model.date_of(src.column()), code))
        changes, leave, skipped = ops.cells_to_edit(r, cells)
        if not changes and not leave:
            QMessageBox.information(self, "Paste", "Nothing to paste: only S1, S2, S3 and LV can be set by hand."
                                    + (f"\n\n{len(skipped)} cell(s) skipped." if skipped else ""))
            return
        if self._commit(changes=changes, leave_add=leave, reason="Pasted from clipboard", what="Paste") and skipped:
            self.win.lbl_status.setText(self.win.lbl_status.text() + f" {len(skipped)} cell(s) skipped (derived by the rules).")

    # ---------------------------------------------------------------- exports
    def _soft_ack(self) -> bool:
        s = self.win.session
        if s.needs_soft_ack:
            rep = s.result.report
            if not self.win.confirm("Staffing targets not fully met",
                                    f"{len(rep.soft_gaps)} soft target gap row(s) remain. They are listed in the workbook.\n\n"
                                    "Acknowledge and export?", "Acknowledge and export"):
                return False
            s.soft_gap_ack = True
        return True

    def export_filtered(self) -> None:
        win, s = self.win, self.win.session
        ids = self.proxy.visible_employee_ids()
        if not s.can_export or not ids:
            win.error("Export", "There is no valid roster, or no employee matches the current filters.")
            return
        if not self._soft_ack():
            return
        bits = [x for x in (self.f_team.currentData(), self.f_loc.currentData(), self.f_shift.currentData(),
                            self.search.text().strip()) if x]
        note = ", ".join(bits) or "all visible employees"
        slug = "_".join(b.replace(" ", "") for b in bits)[:40] or "filtered"
        chosen = win._ask_save("Save filtered roster", f"ShiftSync_{slug}_{s.year}_{s.month:02d}.xlsx")
        if not chosen:
            return
        dest, overwrite = chosen
        w = CallWorker(export_selection, s.roster, s.result.report, dest, ids, note, source_path=s.path,
                       allow_overwrite=overwrite, soft_gap_ack=True)
        win.start_background(w, lambda out: win.lbl_status.setText(f"Saved {Path(out).name} ({len(ids)} employees)"),
                             "Writing filtered workbook...")

    def export_kind(self, kind: str) -> None:
        win, s = self.win, self.win.session
        if s.roster is None or s.result is None or s.result.report is None:
            return
        chosen = win._ask_save(f"Save {kind} report", f"ShiftSync_{kind}_{s.year}_{s.month:02d}.xlsx")
        if not chosen:
            return
        dest, overwrite = chosen
        w = CallWorker(export_report, s.roster, s.result.report, dest, kind, source_path=s.path, allow_overwrite=overwrite)
        win.start_background(w, lambda out: win.lbl_status.setText(f"Saved {Path(out).name}"), f"Writing {kind} report...")


class _Inspector(QFrame):
    """Employee inspector: weekly sequence, counts, actual end times, exceptions, source row, override."""

    def __init__(self, page: RosterPage):
        super().__init__()
        self.page = page
        self.setObjectName("card")
        self.setMinimumWidth(210)
        lay = QVBoxLayout(self)
        self.title = QLabel("Employee inspector")
        self.title.setObjectName("h2")
        self.body = QLabel("Click a roster row to inspect an employee.")
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.btn = QPushButton("Override a week...")
        self.btn.setEnabled(False)
        self.btn.clicked.connect(self._override)
        lay.addWidget(self.title)
        lay.addWidget(self.body, 1)
        lay.addWidget(self.btn)
        self.emp = None

    def show_employee(self, e) -> None:
        self.emp = e
        r = self.page.model.roster
        t = analytics.employee_totals(r, e.employee_id)
        obs = sorted(analytics.observed_week_shifts(r, e.employee_id).items())
        tz = get_tz(r.policy.timezone)
        lines = [f"<b>{e.name}</b><br>{e.employee_id} &middot; {e.team} / {e.location}" + (f"<br>Phone: {e.phone}" if e.phone else ""),
                 f"<span style='color:gray'>Source: {e.source or 'n/a'}</span>",
                 f"<br><b>Totals</b>: S1 {t.s1} &middot; S2 {t.s2} &middot; S3 {t.s3} &middot; work {t.workdays} &middot; WO {t.wo} &middot; other {t.other}",
                 f"<b>Planned hours</b>: {t.hours:g} h this month"
                 + (f" (includes {t.sat_tail:g} h on Saturdays: Friday S2 ends 00:30)" if t.sat_tail else ""),
                 "<br><b>Weekly sequence</b>"]
        for m, sh in obs:
            ds = [d for d in r.dates if d - timedelta(days=d.weekday()) == m]
            work = [d for d in ds if r.code(e.employee_id, d) in WORK_CODES]
            end = ""
            if work:
                iv = interval_for(work[-1], r.code(e.employee_id, work[-1]), tz, r.policy.friday_alt_end)
                end = f" &middot; last ends {iv[1]:%a %d %b %H:%M}"
            lines.append(f"{m:%d %b}: <b>{sh.value}</b> ({SHIFT_DEFS[sh].text}){end}")
        exc = [x for x in (self.page.win.session.result.report.rotation_exceptions if self.page.win.session.result and
                           self.page.win.session.result.report else []) if x[0] == e.employee_id]
        lines.append("<br><b>Exceptions</b>: " + ("none" if not exc else "<br>".join(f"{d:%d %b}: {w}" for _, d, w in exc)))
        hist = r.history.get(e.employee_id)
        lines.append("<br><b>History</b>: " + (f"{hist.shift.value} for week of {hist.week_start:%d %b %Y}" if hist else "none supplied"))
        self.body.setText("<br>".join(lines))
        self.btn.setEnabled(bool(self.page.win.session.can_export or self.page.win.session.roster is not None))

    def _override(self) -> None:
        win = self.page.win
        s = win.session
        r = s.roster
        if not (self.emp and r):
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Override - {self.emp.name}")
        form = QFormLayout(dlg)
        wk = QComboBox()
        for m, sh in sorted(analytics.observed_week_shifts(r, self.emp.employee_id).items()):
            wk.addItem(f"Week of {m:%d %b} (currently {sh.value})", m)
        sh_cb = QComboBox()
        for sh in Shift:
            sh_cb.addItem(f"{sh.value} {SHIFT_DEFS[sh].label}", sh)
        reason = QPlainTextEdit()
        reason.setPlaceholderText("Reason (required; shown in the Validation & Exceptions sheet)")
        reason.setFixedHeight(70)
        form.addRow("Week", wk)
        form.addRow("New shift", sh_cb)
        form.addRow("Reason", reason)
        note = QLabel("The override is validated against every hard rule. It lives only in this session.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        form.addRow(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        form.addRow(bb)
        if not dlg.exec():
            return
        if not reason.toPlainText().strip():
            QMessageBox.warning(self, "Override", "A reason is required.")
            return
        cand, rep = apply_override(r, self.emp.employee_id, wk.currentData(), Shift(sh_cb.currentData()), reason.toPlainText())
        if cand is None:
            QMessageBox.critical(self, "Override rejected", "The override breaks hard rules and was NOT applied:\n\n"
                                 + "\n".join(f"- {i.message}" for i in rep.errors[:8]))
            return
        s.replace_roster(cand, rep)
        win.refresh_all()
        QTimer.singleShot(0, lambda: self.show_employee(self.emp))


_ = (QHeaderView,)
