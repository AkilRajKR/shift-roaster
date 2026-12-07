from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...services import analytics
from ..widgets.cards import Banner


def _table(headers) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    t.setAlternatingRowColors(False)
    t.horizontalHeader().setStretchLastSection(True)
    t.verticalHeader().setVisible(False)
    return t


class CoveragePage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 14)
        h = QLabel("Coverage & Rotation")
        h.setObjectName("h1")
        lay.addWidget(h)
        self.banner = Banner()
        lay.addWidget(self.banner)
        top = QHBoxLayout()
        self.group = QComboBox()
        self.group.currentIndexChanged.connect(self._fill_cov)
        top.addWidget(QLabel("Team / location"))
        top.addWidget(self.group)
        top.addStretch(1)
        self.ack = QCheckBox("I acknowledge the soft staffing target gaps")
        self.ack.toggled.connect(self._ack)
        top.addWidget(self.ack)
        lay.addLayout(top)
        self.tabs = QTabWidget()
        self.t_cov = _table(["Team / location", "Date", "Day", "S1", "S2", "S3", "S1 tgt", "S2 tgt", "S3 tgt",
                             "Short", "Avail.", "Hard limits"])
        self.t_week = _table(["Week of (Mon)", "S1", "S2", "S3", "Employees on a shift", "Dates in month"])
        self.t_rot = _table(["Employee", "Week of", "Reason"])
        self.t_issues = _table(["Severity", "Code", "Employee", "Date", "Group", "Message"])
        self.t_gaps = _table(["Group", "Date", "Shift", "Target", "Actual", "Short"])
        for t, name in ((self.t_week, "Weekly head-count"), (self.t_cov, "Daily coverage"), (self.t_gaps, "Soft target gaps"),
                        (self.t_rot, "Rotation exceptions"), (self.t_issues, "Validation (hard / warnings)")):
            self.tabs.addTab(t, name)
        lay.addWidget(self.tabs, 1)
        self._rows = []
        self._loading = False

    def _ack(self, on: bool) -> None:
        if not self._loading:
            self.win.session.soft_gap_ack = on
            self.win.refresh_all()

    def refresh(self) -> None:
        s = self.win.session
        r = s.roster
        self._loading = True
        self.ack.setChecked(s.soft_gap_ack)
        self._loading = False
        for t in (self.t_cov, self.t_week, self.t_rot, self.t_issues, self.t_gaps):
            t.setRowCount(0)
        if r is None or s.result is None or s.result.report is None:
            self.banner.show_message("info", "N/A - generate a roster to see coverage and rotation analysis.")
            self.ack.setEnabled(False)
            return
        rep = s.result.report
        self.banner.show_message("warn" if s.is_stale else ("ok" if rep.ok else "error"),
                                 ("STALE roster. " if s.is_stale else "") + rep.summary()
                                 + f"; solver: {r.solver.strategy} / {r.solver.status}"
                                 + (f" ({r.solver.seconds:.2f}s)" if r.solver.seconds else ""))
        self.ack.setEnabled(bool(rep.soft_gaps))
        self._rows = analytics.coverage_rows(r)
        self.group.blockSignals(True)
        self.group.clear()
        self.group.addItem("All groups", "")
        for g in sorted({x.group for x in self._rows}):
            self.group.addItem(g, g)
        self.group.blockSignals(False)
        self._fill_cov()
        for m, v in analytics.weekly_distribution(r):
            blk = next(w for w in r.info.weeks if w.monday == m)
            self._add(self.t_week, [f"{m:%a %d %b %Y}", *v, sum(v), f"{blk.dates[0]:%d %b} - {blk.dates[-1]:%d %b}"], center_from=1)
        for eid, d, why in rep.rotation_exceptions[:5000]:
            self._add(self.t_rot, [eid, f"{d:%d %b %Y}", why])
        for i in rep.issues[:5000]:
            self._add(self.t_issues, [i.severity.value, i.code, i.employee_id, f"{i.on_date:%d %b}" if i.on_date else "",
                                      i.group, i.message])
        for g in rep.soft_gaps[:10000]:
            self._add(self.t_gaps, [g.group, f"{g.on_date:%a %d %b}", g.shift, g.target, g.actual, g.gap], center_from=3)
        for t in (self.t_week, self.t_cov, self.t_rot, self.t_issues, self.t_gaps):
            t.resizeColumnsToContents()
            t.horizontalHeader().setStretchLastSection(True)

    def _fill_cov(self) -> None:
        self.t_cov.setRowCount(0)
        sel = self.group.currentData() or ""
        n = 0
        for x in self._rows:
            if sel and x.group != sel:
                continue
            if x.on_date.weekday() >= 5:
                continue
            short = sum(x.shortage(i) for i in range(3))
            hard = "VIOLATION" if any(x.hard_violation(i) for i in range(3)) else "ok"
            self._add(self.t_cov, [x.group, f"{x.on_date:%d %b}", f"{x.on_date:%a}", *x.counts,
                                   *[("-" if t is None else t) for t in x.target], short, x.available, hard], center_from=3)
            n += 1
            if n > 4000:
                break
        self.t_cov.resizeColumnsToContents()

    @staticmethod
    def _add(t: QTableWidget, vals, center_from: int | None = None) -> None:
        r = t.rowCount()
        t.insertRow(r)
        for c, v in enumerate(vals):
            it = QTableWidgetItem(str(v))
            if center_from is not None and c >= center_from:
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            t.setItem(r, c, it)
