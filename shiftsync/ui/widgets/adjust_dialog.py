"""Team -> Employee -> details flow for per-person settings: fixed shift, employment dates and planned leave.

Kept out of the main flow on purpose: it opens from a button, first lists the teams, then the people of the chosen
team, then the settings of the chosen person. Changes go to the session (in memory) and mark a generated roster stale.
"""

from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...domain.employee import date_ranges
from ...domain.shift import Shift

MAX_LEAVE_SPAN_DAYS = 400


def _qd(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


def _py(q: QDate) -> date:
    return date(q.year(), q.month(), q.day())


class EmployeeAdjustDialog(QDialog):
    PAGE_TEAMS, PAGE_PEOPLE, PAGE_PERSON = 0, 1, 2

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.session = win.session
        self.setWindowTitle("Team & employee adjustments")
        self.setMinimumSize(820, 560)
        self.team: str | None = None
        self.emp_id: str | None = None
        self._leave: set[date] = set()
        self.changed = False

        lay = QVBoxLayout(self)
        self.crumb = QLabel()
        self.crumb.setObjectName("h2")
        lay.addWidget(self.crumb)
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        self.hint.setWordWrap(True)
        lay.addWidget(self.hint)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)

        # ---- step 1: teams
        p1 = QWidget()
        l1 = QVBoxLayout(p1)
        l1.setContentsMargins(0, 0, 0, 0)
        self.teams = QListWidget()
        self.teams.setAccessibleName("Teams")
        self.teams.itemActivated.connect(self._open_team)
        self.teams.itemDoubleClicked.connect(self._open_team)
        l1.addWidget(self.teams)
        b1 = QPushButton("Open team")
        b1.setObjectName("primary")
        b1.clicked.connect(lambda: self._open_team(self.teams.currentItem()))
        l1.addWidget(b1, 0, Qt.AlignmentFlag.AlignRight)
        self.stack.addWidget(p1)

        # ---- step 2: people of one team
        p2 = QWidget()
        l2 = QVBoxLayout(p2)
        l2.setContentsMargins(0, 0, 0, 0)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search name or ID in this team...")
        self.search.textChanged.connect(self._fill_people)
        l2.addWidget(self.search)
        self.people = QTableWidget(0, 7)
        self.people.setHorizontalHeaderLabels(["Employee ID", "Employee Name", "Location", "Phone", "Fixed shift",
                                               "Employment dates", "Planned leave"])
        self.people.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.people.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.people.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.people.verticalHeader().setVisible(False)
        self.people.horizontalHeader().setStretchLastSection(True)
        self.people.cellDoubleClicked.connect(lambda r, _c: self._open_person(r))
        l2.addWidget(self.people, 1)
        b2 = QPushButton("Open employee")
        b2.setObjectName("primary")
        b2.clicked.connect(lambda: self._open_person(self.people.currentRow()))
        l2.addWidget(b2, 0, Qt.AlignmentFlag.AlignRight)
        self.stack.addWidget(p2)

        # ---- step 3: one person
        p3 = QWidget()
        l3 = QVBoxLayout(p3)
        l3.setContentsMargins(0, 0, 0, 0)
        self.person_info = QLabel()
        self.person_info.setTextFormat(Qt.TextFormat.RichText)
        l3.addWidget(self.person_info)

        g1 = QGroupBox("Shift and employment")
        f1 = QFormLayout(g1)
        self.fixed = QComboBox()
        self.fixed.addItem("No fixed shift (rotates S1 > S2 > S3)", None)
        for sh in (Shift.S1, Shift.S2, Shift.S3):
            self.fixed.addItem(f"Always {sh.value}", sh.value)
        self.chk_start = QCheckBox("Starts on")
        self.start = QDateEdit()
        self.start.setCalendarPopup(True)
        self.start.setDisplayFormat("yyyy-MM-dd")
        self.chk_end = QCheckBox("Last working day")
        self.end = QDateEdit()
        self.end.setCalendarPopup(True)
        self.end.setDisplayFormat("yyyy-MM-dd")
        self.chk_start.toggled.connect(self.start.setEnabled)
        self.chk_end.toggled.connect(self.end.setEnabled)
        f1.addRow("Fixed shift", self.fixed)
        f1.addRow(self.chk_start, self.start)
        f1.addRow(self.chk_end, self.end)
        l3.addWidget(g1)

        g2 = QGroupBox("Planned leave (shown as LV, never scheduled)")
        v2 = QVBoxLayout(g2)
        self.leave_list = QListWidget()
        self.leave_list.setMaximumHeight(130)
        self.leave_list.setAccessibleName("Planned leave")
        v2.addWidget(self.leave_list)
        r = QHBoxLayout()
        self.l_from = QDateEdit()
        self.l_to = QDateEdit()
        for w in (self.l_from, self.l_to):
            w.setCalendarPopup(True)
            w.setDisplayFormat("yyyy-MM-dd")
        self.l_from.dateChanged.connect(lambda d: self.l_to.setDate(d) if self.l_to.date() < d else None)
        self.btn_add_leave = QPushButton("Add leave")
        self.btn_add_leave.clicked.connect(self._add_leave)
        self.btn_del_leave = QPushButton("Remove selected")
        self.btn_del_leave.clicked.connect(self._remove_leave)
        r.addWidget(QLabel("From"))
        r.addWidget(self.l_from)
        r.addWidget(QLabel("to"))
        r.addWidget(self.l_to)
        r.addWidget(self.btn_add_leave)
        r.addStretch(1)
        r.addWidget(self.btn_del_leave)
        v2.addLayout(r)
        l3.addWidget(g2)
        l3.addStretch(1)
        self.btn_save = QPushButton("Save this employee")
        self.btn_save.setObjectName("primary")
        self.btn_save.clicked.connect(self._save_person)
        l3.addWidget(self.btn_save, 0, Qt.AlignmentFlag.AlignRight)
        self.stack.addWidget(p3)

        # ---- footer
        foot = QHBoxLayout()
        self.btn_back = QPushButton("Back")
        self.btn_back.clicked.connect(self._back)
        self.btn_close = QPushButton("Done")
        self.btn_close.clicked.connect(self.accept)
        foot.addWidget(self.btn_back)
        foot.addStretch(1)
        foot.addWidget(self.btn_close)
        lay.addLayout(foot)

        self._fill_teams()
        self._show(self.PAGE_TEAMS)

    # ---------------------------------------------------------------- helpers
    def _emps(self):
        return self.session.imported.employees if self.session.imported else []

    def _month_start(self) -> date:
        return date(self.session.year, self.session.month, 1)

    @staticmethod
    def _adjusted(e) -> bool:
        return bool(e.fixed_shift or e.start_date or e.end_date or e.leave_dates)

    def _show(self, page: int) -> None:
        self.stack.setCurrentIndex(page)
        self.btn_back.setVisible(page != self.PAGE_TEAMS)
        if page == self.PAGE_TEAMS:
            self.crumb.setText("Step 1 of 3 - Choose a team")
            self.hint.setText("Fixed shifts, employment dates and planned leave are set per person. "
                              "Pick the team first; employees are listed on the next step.")
        elif page == self.PAGE_PEOPLE:
            self.crumb.setText(f"Step 2 of 3 - {self.team} - Choose an employee")
            self.hint.setText("Double-click a person to set a fixed shift, start/end dates or planned leave dates.")
        else:
            e = self._current()
            self.crumb.setText(f"Step 3 of 3 - {self.team} - {e.name if e else ''}")
            self.hint.setText("Leave dates are skipped by the roster and shown as LV. A fixed shift keeps the person on "
                              "one shift every week. Save, then regenerate the roster to apply.")

    def _current(self):
        return next((e for e in self._emps() if e.employee_id == self.emp_id), None)

    # ------------------------------------------------------------------ step 1
    def _fill_teams(self) -> None:
        self.teams.clear()
        by: dict[str, list] = {}
        for e in self._emps():
            by.setdefault(e.team, []).append(e)
        for t in sorted(by, key=str.casefold):
            n_adj = sum(1 for e in by[t] if self._adjusted(e))
            it = QListWidgetItem(f"{t}   -   {len(by[t])} employee(s)" + (f", {n_adj} with adjustments" if n_adj else ""))
            it.setData(Qt.ItemDataRole.UserRole, t)
            self.teams.addItem(it)
        if self.teams.count():
            self.teams.setCurrentRow(0)

    def _open_team(self, item) -> None:
        if item is None:
            return
        self.team = item.data(Qt.ItemDataRole.UserRole)
        self.search.clear()
        self._fill_people()
        self._show(self.PAGE_PEOPLE)

    # ------------------------------------------------------------------ step 2
    def _fill_people(self) -> None:
        q = self.search.text().strip().casefold()
        rows = [e for e in self._emps() if e.team == self.team
                and (not q or q in e.name.casefold() or q in e.employee_id.casefold())]
        rows.sort(key=lambda e: (e.name.casefold(), e.employee_id))
        self.people.setRowCount(len(rows))
        for i, e in enumerate(rows):
            if e.start_date and e.end_date:
                emp_dates = f"{e.start_date.isoformat()} to {e.end_date.isoformat()}"
            elif e.start_date:
                emp_dates = f"from {e.start_date.isoformat()}"
            elif e.end_date:
                emp_dates = f"until {e.end_date.isoformat()}"
            else:
                emp_dates = ""
            leave = f"{len(e.leave_dates)} day(s)" if e.leave_dates else ""
            vals = [e.employee_id, e.name, e.location, e.phone, e.fixed_shift.value if e.fixed_shift else "", emp_dates, leave]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, e.employee_id)
                self.people.setItem(i, c, it)
        self.people.resizeColumnsToContents()
        self.people.horizontalHeader().setStretchLastSection(True)
        if rows:
            self.people.selectRow(0)

    def _open_person(self, row: int) -> None:
        it = self.people.item(row, 0) if row >= 0 else None
        if it is None:
            return
        self.emp_id = it.data(Qt.ItemDataRole.UserRole)
        e = self._current()
        if e is None:
            return
        base = self._month_start()
        self.fixed.setCurrentIndex(self.fixed.findData(e.fixed_shift.value if e.fixed_shift else None))
        self.chk_start.setChecked(e.start_date is not None)
        self.chk_end.setChecked(e.end_date is not None)
        self.start.setDate(_qd(e.start_date or base))
        self.end.setDate(_qd(e.end_date or (base + timedelta(days=27))))
        self.start.setEnabled(e.start_date is not None)
        self.end.setEnabled(e.end_date is not None)
        self._leave = set(e.leave_dates)
        self.l_from.setDate(_qd(base))
        self.l_to.setDate(_qd(base))
        self._fill_leave()
        self.person_info.setText(f"<b>{e.name}</b> &nbsp; {e.employee_id} &nbsp;|&nbsp; {e.team} / {e.location}"
                                 + (f" &nbsp;|&nbsp; {e.phone}" if e.phone else ""))
        self._show(self.PAGE_PERSON)

    # ------------------------------------------------------------------ step 3
    def _fill_leave(self) -> None:
        self.leave_list.clear()
        for a, b in date_ranges(self._leave):
            n = (b - a).days + 1
            txt = f"{a:%a %d %b %Y}" if a == b else f"{a:%a %d %b %Y}  to  {b:%a %d %b %Y}   ({n} days)"
            it = QListWidgetItem(txt)
            it.setData(Qt.ItemDataRole.UserRole, (a, b))
            self.leave_list.addItem(it)

    def _add_leave(self) -> None:
        a, b = _py(self.l_from.date()), _py(self.l_to.date())
        if b < a:
            QMessageBox.warning(self, "Leave", "The leave end date is before its start date.")
            return
        if (b - a).days > MAX_LEAVE_SPAN_DAYS:
            QMessageBox.warning(self, "Leave", f"A single leave period can be at most {MAX_LEAVE_SPAN_DAYS} days.")
            return
        self._leave.update(a + timedelta(days=i) for i in range((b - a).days + 1))
        self._fill_leave()

    def _remove_leave(self) -> None:
        for it in self.leave_list.selectedItems():
            a, b = it.data(Qt.ItemDataRole.UserRole)
            self._leave.difference_update(a + timedelta(days=i) for i in range((b - a).days + 1))
        self._fill_leave()

    def _save_person(self) -> None:
        e = self._current()
        if e is None:
            return
        start = _py(self.start.date()) if self.chk_start.isChecked() else None
        end = _py(self.end.date()) if self.chk_end.isChecked() else None
        if start and end and end < start:
            QMessageBox.warning(self, "Employment dates", "The last working day is before the start date.")
            return
        fixed = self.fixed.currentData()
        self.session.update_employee(e.employee_id, fixed_shift=Shift(fixed) if fixed else None,
                                     start_date=start, end_date=end, leave_dates=frozenset(self._leave))
        self.changed = True
        self._fill_people()
        self._fill_teams()
        self._show(self.PAGE_PEOPLE)

    def _back(self) -> None:
        cur = self.stack.currentIndex()
        if cur == self.PAGE_PERSON:
            self._show(self.PAGE_PEOPLE)
        elif cur == self.PAGE_PEOPLE:
            self._fill_teams()
            self._show(self.PAGE_TEAMS)
