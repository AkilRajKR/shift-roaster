"""Compact dialogs for roster operations: bulk shift edit and leave management with impact preview."""

from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from ...domain.shift import SHIFT_DEFS, Shift
from ...services import insights
from ..workers.workers import CallWorker


class EditSelectedDialog(QDialog):
    """Set the shift of every selected person-week in one go. The reason is pre-filled so it is one click."""

    def __init__(self, parent, n_people: int, n_weeks: int):
        super().__init__(parent)
        self.setWindowTitle("Edit selected shifts")
        form = QFormLayout(self)
        self.shift = QComboBox()
        for sh in Shift:
            self.shift.addItem(f"{sh.value}  {SHIFT_DEFS[sh].label}", sh.value)
        self.reason = QLineEdit("Manual adjustment")
        form.addRow(QLabel(f"{n_people} employee(s), {n_weeks} person-week(s) selected."))
        form.addRow("Set shift to", self.shift)
        form.addRow("Reason", self.reason)
        note = QLabel("The change is validated against every hard rule first; if any rule would break nothing is changed. "
                      "Undo (Ctrl+Z) restores the previous roster.")
        note.setWordWrap(True)
        note.setObjectName("muted")
        form.addRow(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        form.addRow(bb)

    def value(self) -> tuple[str, str]:
        return self.shift.currentData(), self.reason.text().strip()


class LeaveDialog(QDialog):
    """Search people directly, pick a date range, see the coverage impact, then apply (or remove) leave for all of them."""

    def __init__(self, parent, session, preselected: list[str] | None = None):
        super().__init__(parent)
        self.session = session
        self.setWindowTitle("Leave")
        self.resize(560, 560)
        r = session.roster
        lay = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search name, ID or team...")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search employees")
        lay.addWidget(self.search)
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setAccessibleName("Employees")
        pre = set(preselected or [])
        for e in r.employees:
            it = QListWidgetItem(f"{e.name}  ({e.employee_id}, {e.team})")
            it.setData(Qt.ItemDataRole.UserRole, e.employee_id)
            self.list.addItem(it)
            if e.employee_id in pre:
                it.setSelected(True)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.btn_all = QPushButton("Select all shown")
        row.addWidget(self.btn_all)
        row.addStretch(1)
        lay.addLayout(row)
        form = QFormLayout()
        first, last = r.info.first, r.info.last
        self.d1, self.d2 = QDateEdit(), QDateEdit()
        for d in (self.d1, self.d2):
            d.setCalendarPopup(True)
            d.setDisplayFormat("yyyy-MM-dd")
            d.setDateRange(QDate(first.year, first.month, first.day), QDate(last.year, last.month, last.day))
        mon = first + timedelta(days=(7 - first.weekday()) % 7)
        for d, v in ((self.d1, mon), (self.d2, mon)):
            d.setDate(QDate(v.year, v.month, v.day))
        self.mode = QComboBox()
        self.mode.addItem("Add leave", "add")
        self.mode.addItem("Remove leave", "remove")
        form.addRow("From", self.d1)
        form.addRow("To", self.d2)
        form.addRow("Action", self.mode)
        lay.addLayout(form)
        self.impact = QLabel("Preview the impact before applying.")
        self.impact.setWordWrap(True)
        self.impact.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.impact)
        bb = QDialogButtonBox()
        self.btn_preview = bb.addButton("Preview impact", QDialogButtonBox.ButtonRole.ActionRole)
        self.btn_apply = bb.addButton("Apply", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton(QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.search.textChanged.connect(self._filter)
        self.btn_all.clicked.connect(self._select_shown)
        self.btn_preview.clicked.connect(self.preview)

    def _filter(self, text: str) -> None:
        q = text.strip().casefold()
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setHidden(bool(q) and q not in it.text().casefold())

    def _select_shown(self) -> None:
        for i in range(self.list.count()):
            it = self.list.item(i)
            it.setSelected(not it.isHidden())

    def ids(self) -> list[str]:
        return [it.data(Qt.ItemDataRole.UserRole) for it in self.list.selectedItems()]

    def dates(self) -> list[date]:
        a, b = self.d1.date().toPython(), self.d2.date().toPython()
        if b < a:
            a, b = b, a
        return [a + timedelta(days=i) for i in range((b - a).days + 1)]

    def remove(self) -> bool:
        return self.mode.currentData() == "remove"

    def preview(self) -> None:
        ids = self.ids()
        if not ids:
            self.impact.setText("Select at least one employee.")
            return
        if self.remove():
            self.impact.setText("Removing leave puts these people back on their planned shift; nothing becomes short.")
            return
        imp = insights.leave_impact(self.session.roster, ids, self.dates())
        if imp.errors:
            self.impact.setText("<b>Edited in place this would break a hard rule</b> (for example a whole week off breaks "
                                "rotation continuity): " + "; ".join(imp.errors[:2]) + "<br>Applying will recalculate only "
                                "the affected team(s) instead.")
            return
        lines = [f"<b>{len(imp.new_shortages)}</b> new shortage(s) if applied."]
        for g, d, sh, gap in imp.new_shortages[:5]:
            lines.append(f"&bull; {g} {d:%a %d %b} {sh}: short by {gap}")
        if imp.replacements:
            lines.append("<b>Possible replacements</b>: " + "; ".join(
                f"{x.name} {x.from_shift}→{x.to_shift} (week of {x.monday:%d %b})" for x in imp.replacements[:3]))
        self.impact.setText("<br>".join(lines))


class WhatIfDialog(QDialog):
    """Explore a scenario on a copy; compare with the approved roster; apply only on request."""

    KINDS = (("leave", "Extra leave / unavailability"), ("remove", "Remove employees"), ("add", "Add an employee"),
             ("move", "Move to another team / location"), ("coverage", "Change staffing targets"),
             ("shift", "Temporary shift change (one week)"))

    def __init__(self, parent, win):
        super().__init__(parent)
        from PySide6.QtWidgets import QSpinBox
        self.win, self.result = win, None
        self.setWindowTitle("What-if analysis")
        self.resize(640, 640)
        r = win.session.roster
        lay = QVBoxLayout(self)
        note = QLabel("Try a change on a copy. The approved roster stays untouched until you press Apply.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.kind = QComboBox()
        for k, label in self.KINDS:
            self.kind.addItem(label, k)
        lay.addWidget(self.kind)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search employees...")
        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        for e in r.employees:
            it = QListWidgetItem(f"{e.name}  ({e.employee_id}, {e.team})")
            it.setData(Qt.ItemDataRole.UserRole, e.employee_id)
            self.list.addItem(it)
        lay.addWidget(self.search)
        lay.addWidget(self.list, 1)
        form = QFormLayout()
        first, last = r.info.first, r.info.last
        self.d1, self.d2 = QDateEdit(), QDateEdit()
        mon = first + timedelta(days=(7 - first.weekday()) % 7)
        for d in (self.d1, self.d2):
            d.setCalendarPopup(True)
            d.setDisplayFormat("yyyy-MM-dd")
            d.setDateRange(QDate(first.year, first.month, first.day), QDate(last.year, last.month, last.day))
            d.setDate(QDate(mon.year, mon.month, mon.day))
        self.team = QComboBox()
        self.team.setEditable(True)
        for t in sorted({e.team for e in r.employees}, key=str.casefold):
            self.team.addItem(t)
        self.location = QLineEdit()
        self.new_id, self.new_name = QLineEdit(), QLineEdit()
        self.targets = []
        for _ in range(3):
            sp = QSpinBox()
            sp.setRange(-1, 999)
            sp.setValue(-1)
            sp.setSpecialValueText("not set")
            self.targets.append(sp)
        self.shift = QComboBox()
        for sh in Shift:
            self.shift.addItem(sh.value, sh.value)
        self.week = QComboBox()
        for w in r.info.weeks:
            self.week.addItem(f"Week of {w.monday:%d %b}", w.monday)
        rows = (("From", self.d1), ("To", self.d2), ("Team", self.team), ("Location", self.location),
                ("New ID", self.new_id), ("New name", self.new_name), ("S1 target", self.targets[0]),
                ("S2 target", self.targets[1]), ("S3 target", self.targets[2]), ("Shift", self.shift), ("Week", self.week))
        self._rows = {}
        for label, w in rows:
            form.addRow(label, w)
            self._rows[label] = (form.labelForField(w), w)
        lay.addLayout(form)
        self.out = QLabel()
        self.out.setWordWrap(True)
        self.out.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.out)
        bb = QDialogButtonBox()
        self.btn_run = bb.addButton("Run what-if", QDialogButtonBox.ButtonRole.ActionRole)
        self.btn_detail = bb.addButton("Changed assignments...", QDialogButtonBox.ButtonRole.ActionRole)
        self.btn_apply = bb.addButton("Apply to roster", QDialogButtonBox.ButtonRole.AcceptRole)
        bb.addButton(QDialogButtonBox.StandardButton.Close)
        self.btn_apply.setEnabled(False)
        self.btn_detail.setEnabled(False)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.kind.currentIndexChanged.connect(self._layout_for_kind)
        self.search.textChanged.connect(self._filter)
        self.btn_run.clicked.connect(self.run)
        self.btn_detail.clicked.connect(self._detail)
        self._layout_for_kind()

    def _layout_for_kind(self) -> None:
        k = self.kind.currentData()
        show = {"leave": {"From", "To"}, "remove": set(), "add": {"Team", "Location", "New ID", "New name"},
                "move": {"Team", "Location"}, "coverage": {"Team", "S1 target", "S2 target", "S3 target"},
                "shift": {"Shift", "Week"}}[k]
        for label, (lab, w) in self._rows.items():
            lab.setVisible(label in show)
            w.setVisible(label in show)
        need_people = k not in ("add", "coverage")
        self.list.setVisible(need_people)
        self.search.setVisible(need_people)
        self.result = None
        self.btn_apply.setEnabled(False)
        self.btn_detail.setEnabled(False)
        self.out.setText("")

    def _filter(self, text: str) -> None:
        q = text.strip().casefold()
        for i in range(self.list.count()):
            self.list.item(i).setHidden(bool(q) and q not in self.list.item(i).text().casefold())

    def scenario(self):
        from ...domain.employee import Employee
        from ...services.whatif import Scenario
        k = self.kind.currentData()
        ids = tuple(it.data(Qt.ItemDataRole.UserRole) for it in self.list.selectedItems())
        a, b = self.d1.date().toPython(), self.d2.date().toPython()
        if b < a:
            a, b = b, a
        days = tuple(a + timedelta(days=i) for i in range((b - a).days + 1))
        tg = tuple(None if sp.value() < 0 else sp.value() for sp in self.targets)
        new = ()
        if k == "add" and self.new_id.text().strip() and self.new_name.text().strip():
            new = (Employee(self.new_id.text().strip(), self.new_name.text().strip(), self.team.currentText().strip(),
                            self.location.text().strip()),)
        return Scenario(k, ids, days, self.team.currentText().strip(), self.location.text().strip(), tg,  # type: ignore[arg-type]
                        self.shift.currentData() or "", self.week.currentData(), new)

    def run(self) -> None:
        sc = self.scenario()
        self.out.setText("Running the scheduling engine on a copy...")
        started = self.win.start_background(CallWorker(self.win.session.what_if, sc), lambda wr: self._done(sc, wr),
                                            "Running what-if...")
        if not started:
            self.out.setText("Another operation is running; try again in a moment.")

    def _done(self, sc, wr) -> None:
        self.result = wr
        self.btn_apply.setEnabled(wr.ok)
        if not wr.ok:
            self.out.setText(f"<b>Not possible.</b> {wr.reason}")
            self.btn_detail.setEnabled(False)
            return
        c = wr.comparison
        lines = [f"<b>{sc.describe()}</b>",
                 f"Shortage units: {c.shortage_before} → <b>{c.shortage_after}</b> "
                 f"({c.shortage_after - c.shortage_before:+d}); hard errors: {c.errors_before} → {c.errors_after}.",
                 f"New shortages: <b>{len(c.new_shortages)}</b> &middot; resolved: <b>{len(c.resolved_shortages)}</b> &middot; "
                 f"assignments changed: <b>{len(c.changed)}</b> cell(s) for {len({x[0] for x in c.changed})} employee(s)."]
        if c.hours_delta:
            tot = sum(c.hours_delta.values())
            lines.append(f"Planned hours change: {tot:+.2f} h across {len(c.hours_delta)} employee(s).")
        if c.employees_added or c.employees_removed:
            lines.append(f"Added {len(c.employees_added)}, removed {len(c.employees_removed)} employee(s).")
        if wr.teams:
            lines.append(f"Only recalculated: {', '.join(wr.teams)}.")
        for g, d, sh, gap in c.new_shortages[:4]:
            lines.append(f"&bull; new: {g} {d:%a %d %b} {sh} short by {gap}")
        self.out.setText("<br>".join(lines))
        self.btn_detail.setEnabled(bool(c.changed))

    def _detail(self) -> None:
        from .insight_views import DrillDialog
        c = self.result.comparison
        DrillDialog(self, "Changed assignments", ("ID", "Name", "Date", "Before", "After"),
                    [(i, n, f"{d:%Y-%m-%d}", a, b) for i, n, d, a, b in c.changed]).exec()
