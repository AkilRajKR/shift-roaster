"""Monthly Report: a maximised, non-modal detail view. All numbers come from `services.report` (nothing is calculated here)."""

from __future__ import annotations

from datetime import date, datetime

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ...services.report import Report, ReportFilter, Table
from .. import theme

VISIBLE_ROWS = 14  # taller tables scroll inside their own frame
ROW_H = 24


class ReportTableModel(QAbstractTableModel):
    """Read-only view of one report table (cheap even for thousands of rows)."""

    def __init__(self, table: Table, parent=None):
        super().__init__(parent)
        self.t = table

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.t.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.t.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return self.t.headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        v = self.t.rows[index.row()][index.column()]
        if role == Qt.ItemDataRole.DisplayRole:
            if isinstance(v, datetime):
                return f"{v:%Y-%m-%d}"
            if isinstance(v, date):
                return f"{v:%d %b %Y}"
            if isinstance(v, float):
                return f"{v:,.2f}"
            return "" if v is None else str(v)
        if role == Qt.ItemDataRole.TextAlignmentRole and not isinstance(v, str):
            return int(Qt.AlignmentFlag.AlignCenter)
        if role in (Qt.ItemDataRole.BackgroundRole, Qt.ItemDataRole.ForegroundRole) and isinstance(v, str):
            cells = theme.tokens().cells
            if index.column() in self.t.shift_cols and v in cells:
                bg, fg = cells[v]
                return QBrush(QColor(bg if role == Qt.ItemDataRole.BackgroundRole else fg))
        if role == Qt.ItemDataRole.ToolTipRole and isinstance(v, str) and len(v) > 40:
            return v
        return None


class Section(QFrame):
    """A collapsible block: a header button with a one-line takeaway, tables inside."""

    def __init__(self, title: str, headline: str, tables, expanded: bool, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        v = QVBoxLayout(self)
        v.setContentsMargins(10, 6, 10, 8)
        v.setSpacing(6)
        self.toggle = QToolButton()
        self.toggle.setCheckable(True)
        self.toggle.setChecked(expanded)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setStyleSheet("QToolButton { border: none; font-weight: 700; text-align: left; padding: 4px; }")
        self.toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._title, self._headline = title, headline
        self.toggle.toggled.connect(self._toggled)
        v.addWidget(self.toggle)
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(4, 0, 4, 0)
        bl.setSpacing(8)
        self.views: list[QTableView] = []
        for t in tables:
            cap = QLabel(t.title)
            cap.setObjectName("h2")
            bl.addWidget(cap)
            if t.note:
                n = QLabel(t.note)
                n.setObjectName("muted")
                n.setWordWrap(True)
                bl.addWidget(n)
            bl.addWidget(self._view(t))
        if not tables:
            msg = QLabel("Nothing to report for the current selection.")
            msg.setObjectName("muted")
            bl.addWidget(msg)
        v.addWidget(self.body)
        self.body.setVisible(expanded)
        self._toggled(expanded)

    def _view(self, t: Table) -> QTableView:
        tv = QTableView()
        tv.setModel(ReportTableModel(t, tv))
        tv.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tv.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tv.setAlternatingRowColors(True)
        tv.verticalHeader().setVisible(False)
        tv.verticalHeader().setDefaultSectionSize(ROW_H)
        hh = tv.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hh.setStretchLastSection(True)
        hh.setDefaultSectionSize(110)
        n = len(t.rows)
        tv.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        if n <= VISIBLE_ROWS:
            tv.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        tv.setFixedHeight(min(n, VISIBLE_ROWS) * ROW_H + 34 + 18)
        # content-sized columns, capped so one long text never pushes the rest off screen
        if n:
            tv.resizeColumnsToContents()
            for c in range(len(t.headers)):
                tv.setColumnWidth(c, max(70, min(tv.columnWidth(c) + 8, 360)))
        self.views.append(tv)
        return tv

    def _toggled(self, on: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.toggle.setText(f"  {self._title}" + (f"   –   {self._headline}" if self._headline else ""))
        self.body.setVisible(on)


class ReportDialog(QDialog):
    """Opens maximised, stays open while the user keeps working, and refreshes itself when the roster changes."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Monthly Report")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setModal(False)
        self.resize(1180, 760)
        self._expanded: dict[str, bool] = {}
        self._building = False
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(8)
        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("h1")
        head.addWidget(self.title)
        head.addStretch(1)
        self.btn_export = QPushButton("Export report…")
        self.btn_export.setToolTip("Save the Monthly Analytical Report as an Excel workbook")
        self.btn_export.clicked.connect(lambda: self.win.export_monthly("report"))
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.close)
        head.addWidget(self.btn_export)
        head.addWidget(self.btn_close)
        root.addLayout(head)

        fl = QHBoxLayout()
        fl.setSpacing(8)
        self.cb: dict[str, QComboBox] = {}
        for key, label in (("location", "Location"), ("team", "Team"), ("shift", "Shift"), ("week", "Week")):
            fl.addWidget(QLabel(label))
            c = QComboBox()
            c.setAccessibleName(f"{label} filter")
            c.setMinimumWidth(130 if key != "week" else 220)
            c.currentIndexChanged.connect(self._filter_changed)
            self.cb[key] = c
            fl.addWidget(c)
        self.btn_reset = QPushButton("Show everything")
        self.btn_reset.clicked.connect(self.reset_filters)
        fl.addWidget(self.btn_reset)
        fl.addStretch(1)
        root.addLayout(fl)
        self.lbl_summary = QLabel()
        self.lbl_summary.setObjectName("muted")
        self.lbl_summary.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_summary.setWordWrap(True)
        root.addWidget(self.lbl_summary)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        root.addWidget(self.scroll, 1)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(80)
        self._refresh_timer.timeout.connect(self._rebuild)
        self.report: Report | None = None

    # ------------------------------------------------------------------ API
    def open_report(self) -> None:
        self.refresh()
        self.showMaximized()
        self.raise_()
        self.activateWindow()

    def refresh(self) -> None:
        """Called whenever the roster changed; rebuilds from the session's (cached, incremental) report."""
        if not self.isVisible() and self.report is not None:
            self.report = None  # recomputed when next opened
        if self.isVisible() or self.report is None:
            self._fill_filters()
            self._rebuild()

    def reset_filters(self) -> None:
        for c in self.cb.values():
            c.blockSignals(True)
            c.setCurrentIndex(0)
            c.blockSignals(False)
        self._rebuild()

    def current_filter(self) -> ReportFilter:
        return ReportFilter(self.cb["location"].currentData(), self.cb["team"].currentData(),
                            self.cb["shift"].currentData(), self.cb["week"].currentData())

    # ------------------------------------------------------------ internals
    def _fill_filters(self) -> None:
        r = self.win.session.roster
        if r is None:
            return
        from ...services.report import filter_options as fo
        opts = fo(r)
        self._building = True
        spec = {"location": ("All locations", [(x, x) for x in opts["locations"]]),
                "team": ("All teams", [(x, x) for x in opts["teams"]]),
                "shift": ("All shifts", [(x, x) for x in opts["shifts"]]),
                "week": ("Whole month", [(m, lab) for m, lab in opts["weeks"]])}
        for key, (first, items) in spec.items():
            c = self.cb[key]
            cur = c.currentData()
            c.blockSignals(True)
            c.clear()
            c.addItem(first, None)
            for data, lab in items:
                c.addItem(lab, data)
            i = c.findData(cur)
            c.setCurrentIndex(i if i >= 0 else 0)  # a filter whose value vanished falls back to "all"
            c.blockSignals(False)
        self._building = False

    def _filter_changed(self) -> None:
        if not self._building:
            self._refresh_timer.start()

    def _rebuild(self) -> None:
        s = self.win.session
        rep = s.monthly_report(self.current_filter())
        if rep is None:
            self.report = None
            self.close()
            return
        self.report = rep
        self.title.setText(f"Monthly Report – {rep.title}")
        state = s.save_state
        sub = [rep.filter.describe()]
        if state:
            sub.append(f"roster {state.lower()}")
        self.lbl_summary.setText(" · ".join(f"<b>{k}</b>: {v}" for k, v in rep.summary) + "<br>" + " · ".join(sub))
        # remember which sections the user opened, then rebuild the section widgets
        content = QWidget()
        v = QVBoxLayout(content)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(8)
        old = self.scroll.widget()
        scroll_pos = self.scroll.verticalScrollBar().value()
        if old is not None:
            for sec in old.findChildren(Section):
                self._expanded[sec._title] = sec.toggle.isChecked()
        for i, sec in enumerate(rep.sections):
            expanded = self._expanded.get(sec.title, i == 0)
            v.addWidget(Section(sec.title, sec.headline, sec.tables, expanded))
        v.addStretch(1)
        self.scroll.setWidget(content)
        self.scroll.verticalScrollBar().setValue(scroll_pos)
        self.btn_export.setEnabled(not self.win.busy)

    def closeEvent(self, ev) -> None:
        self.report = None
        super().closeEvent(ev)

