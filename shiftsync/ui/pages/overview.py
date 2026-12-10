from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ...domain.policies import FridayMode, RotationMode, WeekendPolicy
from ...scheduling.calendar_utils import month_info
from ...services import analytics, insights
from .. import theme
from ..widgets.cards import Banner, KpiCard, MiniCalendar
from ..widgets.charts import HBarChart, HistogramChart, StackedBarChart
from ..widgets.insight_views import DrillDialog, FairnessView, HeatmapView, SmartFixView
from ..widgets.ops_dialogs import WhatIfDialog


class OverviewPage(QWidget):
    """Single-screen dashboard: nothing needs vertical page scrolling; the space is shared by the team table and charts."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        outer.addWidget(self.stack)

        # ---------------------------------------------------- empty state: one big button
        empty = QWidget()
        empty.setObjectName("page")
        el = QVBoxLayout(empty)
        el.addStretch(3)
        self.btn_choose = QPushButton("Choose workbook")
        self.btn_choose.setObjectName("primaryBig")
        self.btn_choose.setMinimumSize(460, 110)
        self.btn_choose.setAccessibleName("Choose workbook: opens a file picker for your employee Excel file")
        self.btn_choose.clicked.connect(self.win.choose_file)
        el.addWidget(self.btn_choose, 0, Qt.AlignmentFlag.AlignHCenter)
        hint = QLabel("Opens a file picker on this computer. Pick the Excel (.xlsx) file with your employees.\n"
                      "Team, name, ID, location and phone columns are recognised automatically. Nothing is uploaded.")
        hint.setObjectName("muted")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addSpacing(14)
        el.addWidget(hint)
        el.addStretch(4)
        self.stack.addWidget(empty)

        # ------------------------------------------------ ready page: workbook read, nothing generated yet
        ready = QWidget()
        ready.setObjectName("page")
        rl = QVBoxLayout(ready)
        rl.setContentsMargins(40, 30, 40, 30)
        rl.addStretch(2)
        self.ready_title = QLabel()
        self.ready_title.setObjectName("h1")
        self.ready_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ready_summary = QLabel()
        self.ready_summary.setTextFormat(Qt.TextFormat.RichText)
        self.ready_summary.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.ready_summary.setWordWrap(True)
        self.ready_banner = Banner()
        self.btn_ready_report = QPushButton("Validation report")
        self.btn_ready_report.setObjectName("secondary")
        self.btn_ready_report.setToolTip("Every import finding with its row, column, reason and the recommended correction")
        self.btn_ready_report.clicked.connect(self.show_validation_report)
        self.ready_hint = QLabel("Check the month in the top bar, then press <b>Generate Roster</b>.")
        self.ready_hint.setTextFormat(Qt.TextFormat.RichText)
        self.ready_hint.setObjectName("muted")
        self.ready_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        rl.addWidget(self.ready_title)
        rl.addSpacing(8)
        rl.addWidget(self.ready_summary)
        rl.addSpacing(12)
        rl.addWidget(self.ready_banner)
        rl.addWidget(self.btn_ready_report, 0, Qt.AlignmentFlag.AlignHCenter)
        rl.addSpacing(10)
        rl.addWidget(self.ready_hint)
        rl.addStretch(3)
        self._ready_page = ready  # added to the stack after the dashboard so that index 1 stays the dashboard

        # ------------------------------------------------------------------- dashboard
        dash = QWidget()
        dash.setObjectName("page")
        lay = QVBoxLayout(dash)
        lay.setContentsMargins(18, 12, 18, 12)
        lay.setSpacing(10)
        hl = QHBoxLayout()
        title = QLabel("Overview")
        title.setObjectName("h1")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("muted")
        hl.addWidget(title)
        hl.addSpacing(12)
        hl.addWidget(self.subtitle, 1)
        lay.addLayout(hl)
        self.banner = Banner()
        lay.addWidget(self.banner)

        self.summary = QLabel()
        self.summary.setObjectName("muted")
        self.summary.setTextFormat(Qt.TextFormat.RichText)
        self.btn_whatif = QPushButton("What-if...")
        self.btn_whatif.setObjectName("info")
        self.btn_whatif.setToolTip("Try extra leave, staffing changes, additions or removals on a copy and compare")
        self.btn_whatif.clicked.connect(self.open_whatif)
        sl = QHBoxLayout()
        sl.addWidget(self.summary, 1)
        sl.addWidget(self.btn_whatif)
        lay.addLayout(sl)

        kl = QHBoxLayout()
        kl.setSpacing(8)
        self.cards: dict[str, KpiCard] = {}
        # key, caption, drill-down KPI key (None = not drillable)
        self._drill = {"employees": "employees", "leave": "leave", "unassigned": "unassigned", "coverage": "under",
                       "under": "under", "violations": "violations", "hours": None, "planned": None, "teams": "employees"}
        self._tone = {"employees": "teal", "teams": "indigo", "leave": "amber", "unassigned": "coral",
                      "coverage": "emerald", "under": "coral", "violations": "amber", "planned": "indigo", "hours": "teal"}
        for k, lab in (("employees", "Employees"), ("teams", "Teams"), ("leave", "On leave"),
                       ("unassigned", "Unassigned"), ("coverage", "Target coverage"), ("under", "Understaffed shifts"),
                       ("violations", "Policy findings"), ("planned", "Planned shifts"), ("hours", "Planned hours")):
            c = KpiCard(lab)
            c.set_tone(self._tone[k])
            c.setMinimumWidth(96)
            self.cards[k] = c
            kl.addWidget(c, 1)
            if self._drill[k]:
                c.clicked.connect(lambda key=self._drill[k]: self.drill(key))
        lay.addLayout(kl)

        main = QHBoxLayout()
        main.setSpacing(12)
        tv = QFrame()
        tv.setObjectName("card")
        tl = QVBoxLayout(tv)
        tl.setContentsMargins(12, 10, 12, 10)
        th = QHBoxLayout()
        t_title = QLabel("Team shifts for the month")
        t_title.setObjectName("h2")
        th.addWidget(t_title)
        th.addStretch(1)
        th.addWidget(QLabel("Team"))
        self.team_filter = QComboBox()
        self.team_filter.setAccessibleName("Team filter")
        self.team_filter.setMinimumWidth(200)
        self.team_filter.currentIndexChanged.connect(self._refresh_team_view)
        th.addWidget(self.team_filter)
        tl.addLayout(th)
        self.team_note = QLabel()
        self.team_note.setObjectName("muted")
        self.team_note.setWordWrap(True)
        tl.addWidget(self.team_note)
        self.team_table = QTableWidget()
        self.team_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.team_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.team_table.verticalHeader().setVisible(False)
        self.team_table.verticalHeader().setDefaultSectionSize(26)
        tl.addWidget(self.team_table, 1)
        main.addWidget(tv, 8)

        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("QTabBar::tab { padding: 6px 9px; }")
        self.tabs.setUsesScrollButtons(False)
        self.c_week = StackedBarChart("Head-count by Monday week")
        self.c_team = HBarChart("Assigned working days by team / location", stacked=True)
        self.c_gap = HBarChart("Staffing gaps vs targets (head-count units)", stacked=False, unit="short")
        self.c_gap.color_code = "S2"
        self.c_bal = HistogramChart("Rotation balance (employees by weeks per shift)")
        for name, w in (("Weeks", self.c_week), ("Teams", self.c_team), ("Gaps", self.c_gap), ("Balance", self.c_bal)):
            self.tabs.addTab(w, name)
        cal = QWidget()
        cl = QVBoxLayout(cal)
        self.cal_title = QLabel()
        self.cal_title.setObjectName("h2")
        self.calendar = MiniCalendar()
        self.cal_note = QLabel()
        self.cal_note.setObjectName("muted")
        self.cal_note.setWordWrap(True)
        cl.addWidget(self.cal_title)
        cl.addWidget(self.calendar, 1)
        cl.addWidget(self.cal_note)
        self.tabs.addTab(cal, "Month")
        self.policy_text = QLabel()
        self.policy_text.setWordWrap(True)
        self.policy_text.setTextFormat(Qt.TextFormat.RichText)
        self.policy_text.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.policy_text.setContentsMargins(10, 10, 10, 10)
        self.tabs.addTab(self.policy_text, "Policy")
        main.addWidget(self.tabs, 3)
        team_page = QWidget()
        team_page.setLayout(main)
        main.setContentsMargins(0, 4, 0, 0)
        self.views = QTabWidget()
        self.views.setDocumentMode(True)
        self.heat = HeatmapView(self.win)
        self.fix = SmartFixView(self.win)
        self.fair = FairnessView(self.win)
        for w, name in ((team_page, "Team shifts"), (self.heat, "Coverage heatmap"), (self.fix, "Smart Fix"),
                        (self.fair, "Workload && fairness")):
            self.views.addTab(w, name)
        self.views.currentChanged.connect(self._view_changed)
        lay.addWidget(self.views, 1)
        self.stack.addWidget(dash)
        self.stack.addWidget(self._ready_page)

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        s = self.win.session
        imp = s.imported
        info = month_info(s.year, s.month)
        st = s.roster_state
        self.stack.setCurrentIndex({"none": 0, "imported": 2, "generated": 1, "historical": 1}[st])
        self._banner()
        c = self.cards
        self.cal_title.setText(f"{info.label} calendar")
        self.calendar.set_info(info)
        self.cal_note.setText(
            f"{info.days} days = {info.workdays} weekdays + {info.weekend_days} weekend days; "
            f"{len(info.weeks)} Monday-based week blocks"
            + (" (first week partial)" if info.weeks[0].is_partial else "")
            + (f"; leap year, February has {info.days} days" if info.is_leap and info.month == 2 else ""))
        if imp is None:
            return
        sm = insights.import_summary(imp)
        import_line = (
            f"<b>{sm.total_records}</b> records &middot; <b>{sm.valid}</b> valid &middot; <b>{sm.invalid}</b> invalid &middot; "
            f"<b>{sm.duplicates}</b> duplicate &middot; <b>{sm.locations}</b> locations &middot; <b>{sm.teams}</b> teams &middot; "
            f"<b>{sm.restricted}</b> with scheduling restrictions")
        self.btn_ready_report.setText(f"Validation report ({len(imp.issues)})")
        self.ready_title.setText(f"{imp.source_name}  -  ready for {info.label}")
        self.ready_summary.setText(import_line)
        self.btn_whatif.setEnabled(s.roster is not None and not s.is_stale)
        origin = "Saved roster" if s.from_history else imp.source_name
        self.subtitle.setText(f"{info.label}  |  {origin} ({len(imp.employees)} employees)"
                              + (f"  |  {s.save_state}" if s.roster is not None else ""))
        r = s.roster
        if r is not None:  # essential monthly figures, from the same report the "View Monthly Report" window shows
            rep = s.monthly_report()
            if rep is not None:
                d = dict(rep.summary)
                self.summary.setText(
                    f"<b>{d['Working days']}</b> working days &middot; <b>{d['Assigned employees']}</b> assigned &middot; "
                    f"<b>{d['Unassigned employees']}</b> unassigned &middot; coverage <b>{d['Overall staffing coverage'].split(' (')[0]}</b>"
                    f" &middot; <b>{d['Scheduling exceptions']}</b> scheduling exception(s)"
                    f" &middot; {rep.hard_count} hard-rule violation(s)")
        c["employees"].set_value(len(imp.employees))
        c["teams"].set_value(len(imp.teams))
        if r is not None:
            ik = insights.kpis(r, s.result.report)
            c["leave"].set_value(ik["leave"].value)
            c["unassigned"].set_value(ik["unassigned"].value)
            c["under"].set_value(ik["under"].value)
            c["violations"].set_value(ik["violations"].value)
            for key, kk in self._drill.items():
                if kk:
                    c[key].set_drill(True, "Click to see the details behind this number")
            k = analytics.kpis(r)
            c["planned"].set_value(f"{k['planned_assignments']:,}")
            cov = k["coverage_pct"]
            c["coverage"].set_value(None if cov is None else f"{cov:.1f}%",
                                    f"{k['shortage_units']} short" if cov is not None else "no targets")
            tot = [analytics.employee_totals(r, e.employee_id) for e in r.employees]
            hrs = [t.hours for t in tot]
            c["hours"].set_value(f"{sum(hrs):,.0f}", f"{min(hrs):g}-{max(hrs):g} h each" if hrs else "")
            rows = analytics.coverage_rows(r)
            self._fill_team_filter(r)
            self.c_week.set_data([(f"{m:%d %b}", v) for m, v in analytics.weekly_distribution(r, self._team())])
            self.c_team.set_rows(analytics.team_distribution(r))
            gaps = analytics.staffing_gap_summary(rows)
            self.c_gap.set_rows([(g, (v,)) for g, v in gaps if v > 0],
                                "No staffing gaps: every soft target is met" if r else None)
            self.c_bal.set_balance(analytics.rotation_balance(r))
        else:
            for kk in ("planned", "coverage", "hours", "leave", "unassigned", "under", "violations"):
                c[kk].set_value(None)
                c[kk].set_drill(False)
            self.c_week.set_data([])
            self._fill_team_filter(None)
            self.c_team.set_rows([])
            self.c_gap.set_rows([], "N/A - no roster generated yet")
            self.c_bal.set_balance({})
        self.policy_text.setText(self._policy_html())
        self._view_changed(self.views.currentIndex())

    def _view_changed(self, i: int) -> None:
        if self.win.session.imported is None:
            return
        refresher = {1: self.heat.refresh, 2: self.fix.refresh, 3: self.fair.refresh}.get(i)
        if refresher:
            refresher()

    def drill(self, key: str) -> None:
        s = self.win.session
        if s.roster is None or s.result is None or s.result.report is None:
            return
        k = insights.kpis(s.roster, s.result.report)[key]
        DrillDialog(self.win, f"{k.label}: {k.value}", k.headers, k.rows,
                    "These are the exact rows behind the number on the card.").exec()

    def open_whatif(self) -> None:
        s = self.win.session
        if s.roster is None or s.is_stale:
            self.win.error("What-if", "Generate an up-to-date roster first; the what-if compares against it.")
            return
        dlg = WhatIfDialog(self.win, self.win)
        if dlg.exec() and dlg.result is not None and dlg.result.ok:
            s.apply_what_if(dlg.result)
            self.win.lbl_status.setText("What-if applied to the roster. Ctrl+Z on the Monthly Roster undoes it.")
            self.win.refresh_all()

    def show_validation_report(self) -> None:
        imp = self.win.session.imported
        if imp is None:
            return
        rows = insights.validation_rows(imp)
        DrillDialog(self.win, "Import validation report", ("Severity", "Sheet", "Row", "Column", "Reason", "Recommended fix"),
                    [(r["severity"], r["sheet"], r["row"], r["column"], r["reason"], r["fix"]) for r in rows],
                    "No record is silently dropped: errors are excluded from scheduling and listed here. Fix them in the "
                    "Excel file (or with Leave && fixed shifts for dates and shifts) and choose the workbook again."
                    if rows else "No findings: every row was read cleanly.").exec()

    # ---------------------------------------------------------- team filter / team shift table
    def _team(self) -> str | None:
        return self.team_filter.currentData()

    def _fill_team_filter(self, r) -> None:
        names = analytics.team_names(r) if r is not None else []
        current = self._team()
        self.team_filter.blockSignals(True)
        self.team_filter.clear()
        self.team_filter.addItem("All teams", None)
        for n in names:
            self.team_filter.addItem(n, n)
        idx = self.team_filter.findData(current)
        self.team_filter.setCurrentIndex(idx if idx >= 0 else 0)
        self.team_filter.blockSignals(False)
        self._fill_team_table(r)

    def _refresh_team_view(self) -> None:
        r = self.win.session.roster
        self._fill_team_table(r)
        if r is not None:
            self.c_week.set_data([(f"{m:%d %b}", v) for m, v in analytics.weekly_distribution(r, self._team())])

    def _fill_team_table(self, r) -> None:
        t = self.team_table
        t.clear()
        if r is None:
            t.setRowCount(0)
            t.setColumnCount(0)
            self.team_note.setText("Generate a roster to see each team's shifts for the month.")
            return
        mondays, rows = analytics.team_shift_table(r, self._team())
        heads = ["Employee ID", "Employee Name", "Team", "Location", "Phone"] + \
                [f"{m:%d %b}" for m in mondays] + ["Days", "Hours"]
        t.setColumnCount(len(heads))
        t.setHorizontalHeaderLabels(heads)
        t.setRowCount(len(rows))
        tok = theme.tokens()
        for i, row in enumerate(rows):
            vals = [row["id"], row["name"], row["team"], row["location"], row["phone"]]
            for j, v in enumerate(vals):
                t.setItem(i, j, QTableWidgetItem(v))
            for k, sh in enumerate(row["weeks"]):
                code = sh.value if sh is not None else "-"
                it = QTableWidgetItem(code)
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if sh is not None:
                    bg, fg = tok.cells[code]
                    it.setBackground(QBrush(QColor(bg)))
                    it.setForeground(QBrush(QColor(fg)))
                t.setItem(i, 5 + k, it)
            for k, txt in enumerate((str(row["days"]), f"{row['hours']:g}")):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                t.setItem(i, 5 + len(mondays) + k, it)
        for k, m in enumerate(mondays):
            t.horizontalHeaderItem(5 + k).setToolTip(f"Shift for the Monday-week starting {m:%A %d %B %Y}")
        n_w = len(mondays)
        widths = [88, 104, 84, 74, 118] + [58] * n_w + [46, 58]
        hh = t.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for c_i, w_i in enumerate(widths):
            t.setColumnWidth(c_i, w_i)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)  # the name column takes any spare width
        t.setColumnHidden(2, self._team() is not None)  # the team column is redundant once one team is selected
        label = self._team() or "all teams"
        self.team_note.setText(f"{len(rows)} employee(s) in {label}. Each week column shows the one shift "
                               f"(S1/S2/S3) that person works that Monday-week. Hours are planned clock hours for {r.info.label}, "
                               "counted on the day each shift starts (a Friday S2 includes its Saturday 00:30).")


    def _banner(self) -> None:
        s = self.win.session
        res = s.result
        if s.imported and s.imported.errors:
            first = "; ".join(f"{i.sheet} row {i.row or '?'} {i.column}: {i.message}" for i in s.imported.errors[:2])
            self.banner.show_message("error", f"{len(s.imported.errors)} import error(s), scheduling is blocked until the "
                                              f"workbook is fixed. First: {first}")
        elif s.is_stale:
            self.banner.show_message("warn", "The month or policy changed after this roster was generated. "
                                             "The roster is STALE: regenerate before exporting.")
        elif s.from_history and res and res.roster is not None:
            rep = res.report
            self.banner.show_message("info", f"Viewing the saved roster for {res.roster.info.first:%B %Y} "
                                             f"({s.save_state.lower()}). " + (rep.summary() + "." if rep else "")
                                     + " Changes are kept only when you use Export > Save to saved rosters.")
        elif res and res.roster is not None and res.report:
            rep = res.report
            msg = f"Independent validation: {rep.summary()}."
            if rep.soft_gaps:
                self.banner.show_message("warn", msg + " Soft staffing targets are not fully met - review and "
                                                 "acknowledge before export.")
            else:
                self.banner.show_message("ok", msg + " All targets met.")
        elif res and res.status != "OK":
            self.banner.show_message("error", "Generation failed: " + "; ".join(d.message for d in res.diagnostics[:2]))
        else:
            self.banner.hide()
        if s.imported and s.imported.errors:
            first = "; ".join(f"{i.sheet} row {i.row or '?'} {i.column}: {i.message}" for i in s.imported.errors[:2])
            self.ready_banner.show_message("error", f"{len(s.imported.errors)} import error(s), scheduling is blocked until "
                                                    f"the workbook is fixed. First: {first}")
        else:
            self.ready_banner.hide()

    def _policy_html(self) -> str:
        s = self.win.session
        p = s.policy
        imp = s.imported
        rows = []
        rows.append(("Allocation priority", f"S1 → S2 → S3; overflow shift <b>{p.overflow_shift.value}</b>"))
        if imp and not imp.coverage.is_empty:
            rows.append(("Target counts", f"{len(imp.coverage.rules)} coverage rule(s) from the workbook (soft targets, hard min/max)"))
        else:
            rows.append(("Target counts", "Balanced n÷2 per shift; remainder to S1 then S2 (no coverage sheet)"))
        rows.append(("Rotation mode", {"FLEXIBLE_FAIR": "Flexible fair (prefer next shift, never repeat)",
                                       "STRICT_CYCLE": "Strict cycle S1→S2→S3→S1"}[p.rotation_mode.value]))
        if imp:
            hist = len(imp.history)
            rows.append(("Rotation history", f"found for {hist} of {len(imp.employees)} employees" if hist
                         else "<b>missing</b> - rotation starts from the anchor"))
        if p.weekend_policy is None:
            rows.append(("Weekend policy", "<b>not selected</b> - choose in Settings before generating"))
        elif p.weekend_policy == WeekendPolicy.STRICT_CALENDAR:
            rows.append(("Weekend policy", "Strict calendar weekend (Sat 00:00 – Mon 00:00 work-free)"))
        else:
            rows.append(("Weekend policy", "Roster-date weekend: Sat/Sun are WO; a shift belongs to the day it starts"))
        if p.weekend_policy == WeekendPolicy.ROSTER_DATE:
            rows.append(("Friday S2", "Ends <b>Saturday 00:30</b>: that extra half hour is part of the 9.25 h shift and is counted in the hours"))
        elif p.weekend_policy == WeekendPolicy.STRICT_CALENDAR:
            rows.append(("Friday S2 rule", {FridayMode.NONE: "No Friday S2 allowed: S2 weeks are infeasible",
                                            FridayMode.ALTERNATE: f"Alternate S2A ends {p.friday_alt_end:%H:%M} Friday",
                                            FridayMode.EXEMPT: "Friday off (XO) for S2-week employees"}[p.friday_mode]))
        rows.append(("Rotation anchor", f"{p.anchor_strategy.value.replace('_', ' ').title()}"
                     + (f" ({p.anchor_date.isoformat()})" if p.anchor_strategy.value == "ABSOLUTE" else "")))
        rows.append(("Rest / hours", ("min rest %gh" % p.min_rest_hours if p.min_rest_hours is not None else "rest not checked")
                     + (f", max {p.max_weekly_hours:g}h/week" if p.max_weekly_hours else "")
                     + " (organisational settings, not statutory)"))
        _ = RotationMode
        return "<table cellspacing=6>" + "".join(f"<tr><td><b>{a}</b></td><td>{b}</td></tr>" for a, b in rows) + "</table>"
