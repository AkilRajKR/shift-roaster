"""Monthly Report: a maximised, non-modal window that explains the month in pictures.

It shows a verdict in plain words, five headline numbers and a few charts that each answer one question; the long tables
live in the Excel report. Every number comes from `services.report` (nothing is calculated here), so the window and the
workbook always agree, and the window refreshes itself when the roster changes.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...services.report import Report, ReportFilter, Visual, build_visual, filter_options
from .cards import Banner, KpiCard
from .report_charts import (
    ChartCard,
    CoverageGrid,
    DeltaTiles,
    FindingList,
    ShareBars,
    ShiftKey,
    StackedColumns,
)

SHIFTS = ("S1", "S2", "S3")
SHIFT_NAMES = ("S1 General", "S2 Evening", "S3 Night")
VERDICT_KIND = {"ok": "ok", "attention": "warn", "bad": "error"}


class ReportDialog(QDialog):
    """Opens maximised, stays open while the user keeps working, and refreshes itself when the roster changes."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Monthly Report")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setModal(False)
        self.resize(1180, 760)
        self._building = False
        self.report: Report | None = None
        self.visual: Visual | None = None
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 12)
        root.setSpacing(8)

        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("h1")
        head.addWidget(self.title)
        head.addStretch(1)
        self.btn_export = QPushButton("Export report…")
        self.btn_export.setObjectName("success")
        self.btn_export.setToolTip("Save the full Monthly Analytical Report (every table) as an Excel workbook")
        self.btn_export.clicked.connect(lambda: self.win.export_monthly("report"))
        self.btn_close = QPushButton("Close")
        self.btn_close.setObjectName("secondary")
        self.btn_close.clicked.connect(self.close)
        head.addWidget(self.btn_export)
        head.addWidget(self.btn_close)
        root.addLayout(head)

        fl = QHBoxLayout()
        fl.setSpacing(8)
        self.cb: dict[str, QComboBox] = {}
        for key, label in (("location", "Location"), ("team", "Team"), ("shift", "Shift"), ("week", "Week")):
            lab = QLabel(label)
            lab.setObjectName("muted")
            fl.addWidget(lab)
            c = QComboBox()
            c.setAccessibleName(f"{label} filter")
            c.setMinimumWidth(130 if key != "week" else 210)
            c.currentIndexChanged.connect(self._filter_changed)
            self.cb[key] = c
            fl.addWidget(c)
        self.btn_reset = QPushButton("Show everything")
        self.btn_reset.setObjectName("secondary")
        self.btn_reset.clicked.connect(self.reset_filters)
        fl.addWidget(self.btn_reset)
        fl.addStretch(1)
        self.lbl_summary = QLabel()
        self.lbl_summary.setObjectName("muted")
        fl.addWidget(self.lbl_summary)
        root.addLayout(fl)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root.addWidget(self.scroll, 1)
        self._build_body()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(80)
        self._refresh_timer.timeout.connect(self._rebuild)

    # ------------------------------------------------------------------ layout
    def _build_body(self) -> None:
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(12)
        self.banner = Banner()
        v.addWidget(self.banner)

        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        self.tiles: list[KpiCard] = []
        for _ in range(5):
            c = KpiCard("")
            self.tiles.append(c)
            tiles.addWidget(c, 1)
        v.addLayout(tiles)
        self.key = ShiftKey()
        v.addWidget(self.key)

        self.w_weeks = StackedColumns(SHIFTS, SHIFT_NAMES)
        self.w_grid = CoverageGrid()
        self.w_loc = ShareBars(SHIFTS, SHIFT_NAMES, unit="shift-days")
        self.w_hours = ShareBars(("S1",), ("average hours",), unit="h", decimals=1)
        self.w_nights = StackedColumns(("S3",), ("people",))
        self.w_leave = StackedColumns(("LV",), ("leave days",))
        self.cards = {
            "weeks": ChartCard("Who works which shift each week?",
                               "Each bar is one week and each colour is a shift. The number is how many people work it. "
                               "A * marks a part-week at the start or end of the month.", self.w_weeks),
            "grid": ChartCard("Is every team covered each week?",
                              "Each square is one team in one week. Green means the planned number of people; yellow or red "
                              "means people are missing on a shift; blue means more than planned.", self.w_grid),
            "loc": ChartCard("Where do people work?",
                             "Days worked in each location, split by shift. One shift-day is one person working one day.",
                             self.w_loc),
            "nights": ChartCard("Are night shifts shared fairly?",
                                "Each bar counts the people with that many night-shift days (the number under the bar). "
                                "Bars close together mean nights are shared evenly.", self.w_nights),
            "hours": ChartCard("How many hours does each person work?",
                               "Average planned hours per person in each team. A lower number usually means leave or a "
                               "start part-way through the month.", self.w_hours),
            "leave": ChartCard("When is leave taken?", "Leave days in each week of the month.", self.w_leave),
        }
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(12)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        v.addLayout(self.grid)

        self.w_delta = DeltaTiles()
        self.card_delta = ChartCard("How does this month compare with last month?",
                                    "The two months side by side. Arrows show the direction of the change; only coverage is "
                                    "coloured as better or worse.", self.w_delta)
        v.addWidget(self.card_delta)
        self.w_find = FindingList()
        self.card_find = ChartCard("What to look at",
                                   "Plain notes about this roster. Every table behind them is in the Excel report.",
                                   self.w_find)
        v.addWidget(self.card_find)
        v.addStretch(1)
        self.scroll.setWidget(body)

    def _place(self, visible: list[str]) -> None:
        """Lay the visible charts out two per row, in a fixed order; an odd last chart uses the whole row."""
        while self.grid.count():
            self.grid.takeAt(0)
        for name, card in self.cards.items():
            card.setVisible(name in visible)
        for i, name in enumerate(visible):
            r, c = divmod(i, 2)
            span = 2 if (i == len(visible) - 1 and len(visible) % 2 == 1) else 1
            self.grid.addWidget(self.cards[name], r, c, 1, span)

    # ------------------------------------------------------------------ API
    def open_report(self) -> None:
        self.refresh()
        self.showMaximized()
        self.raise_()
        self.activateWindow()

    def refresh(self) -> None:
        """Called whenever the roster changed; redraws from the session's (cached, incremental) report."""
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
        opts = filter_options(r)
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
        flt = self.current_filter()
        rep = s.monthly_report(flt)
        roster = s.roster
        if rep is None or roster is None:
            self.report = None
            self.close()
            return
        self.report = rep
        vis = build_visual(rep, roster, flt)
        self.visual = vis
        self.title.setText(f"Monthly Report – {rep.title}")
        state = s.save_state
        sub = [flt.describe()]
        if state:
            sub.append(f"roster {state.lower()}")
        self.lbl_summary.setText(" · ".join(sub))

        self.banner.show_message(VERDICT_KIND[vis.verdict], vis.headline)
        for card, (label, value, small, tone) in zip(self.tiles, vis.tiles, strict=True):
            card.caption.setText(label)
            card.set_value(value, small)
            card.set_tone(tone)
        self.key.restyle()
        self.w_weeks.set_data(vis.weeks)
        self.w_grid.set_grid(vis.grid_teams, vis.grid_weeks, vis.grid)
        self.w_loc.set_rows((n, tuple(float(x) for x in v)) for n, v in vis.locations)
        self.w_hours.set_rows((t, (h,)) for t, h in vis.team_hours)
        self.w_nights.set_data((lab, (n,)) for lab, n in vis.nights)
        self.w_leave.set_data((lab, (n,)) for lab, n in vis.leave_weeks)
        visible = [k for k, ok in (("weeks", bool(vis.weeks)), ("grid", bool(vis.grid_teams)),
                                   ("loc", bool(vis.locations)), ("hours", bool(vis.team_hours)),
                                   ("nights", bool(vis.nights)), ("leave", bool(vis.leave_weeks))) if ok]
        self._place(visible)
        self.card_delta.setVisible(bool(vis.deltas))  # no empty comparison when there is no previous month
        if vis.deltas:
            self.w_delta.set_deltas(vis.deltas, vis.previous_label, rep.title)
        self.w_find.set_findings(vis.findings)
        self.btn_export.setEnabled(not self.win.busy)

    def closeEvent(self, ev) -> None:
        self.report = None
        super().closeEvent(ev)
