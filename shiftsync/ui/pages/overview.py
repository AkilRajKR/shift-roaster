from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...domain.policies import FridayMode, RotationMode, WeekendPolicy
from ...scheduling.calendar_utils import month_info
from ...services import analytics
from .. import theme
from ..widgets.cards import Banner, KpiCard, MiniCalendar
from ..widgets.charts import HBarChart, HistogramChart, StackedBarChart


class OverviewPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("page")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        body.setObjectName("page")
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(22, 18, 22, 22)
        lay.setSpacing(14)

        title = QLabel("Overview")
        title.setObjectName("h1")
        self.subtitle = QLabel()
        self.subtitle.setObjectName("muted")
        lay.addWidget(title)
        lay.addWidget(self.subtitle)

        # primary call to action: Import -> Select Month -> Generate -> Download
        steps = QFrame()
        steps.setObjectName("card")
        sl = QHBoxLayout(steps)
        sl.setContentsMargins(14, 12, 14, 12)
        self.step_labels: list[QLabel] = []
        for i, txt in enumerate(("1  Import Excel", "2  Select Month & Year", "3  Generate Roster", "4  Download Excel")):
            lab = QLabel(txt)
            lab.setObjectName("h2")
            lab.setAccessibleName(f"Step {txt}")
            self.step_labels.append(lab)
            sl.addWidget(lab)
            if i < 3:
                sl.addWidget(QLabel("›"))
        sl.addStretch(1)
        self.cta = QPushButton("Import Excel")
        self.cta.setObjectName("primary")
        self.cta.setMinimumHeight(36)
        self.cta.clicked.connect(self.win.primary_action)
        sl.addWidget(self.cta)
        lay.addWidget(steps)

        self.banner = Banner()
        lay.addWidget(self.banner)

        grid = QGridLayout()
        grid.setSpacing(10)
        self.cards: dict[str, KpiCard] = {}
        labels = [("employees", "Total employees"), ("teams", "Teams"), ("locations", "Locations"),
                  ("calendar_days", "Calendar days"), ("working_days", "Working days (Mon-Fri)"),
                  ("weekend_days", "Weekend days (Sat/Sun)"), ("planned", "Planned assignments"),
                  ("coverage", "Target coverage"), ("rotation", "Rotation (non-cyclic moves)"),
                  ("weeks", "Monday-based weeks")]
        for i, (k, lab) in enumerate(labels):
            c = KpiCard(lab)
            self.cards[k] = c
            grid.addWidget(c, i // 5, i % 5)
        lay.addLayout(grid)

        # team shift view: separate filter showing each team's shifts for the month
        tv = QFrame()
        tv.setObjectName("card")
        tl = QVBoxLayout(tv)
        th = QHBoxLayout()
        t_title = QLabel("Team shifts for the month")
        t_title.setObjectName("h2")
        th.addWidget(t_title)
        th.addStretch(1)
        th.addWidget(QLabel("Team"))
        self.team_filter = QComboBox()
        self.team_filter.setAccessibleName("Team filter")
        self.team_filter.setMinimumWidth(220)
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
        self.team_table.setMinimumHeight(380)
        self.team_table.verticalHeader().setVisible(False)
        tl.addWidget(self.team_table)
        lay.addWidget(tv)

        mid = QHBoxLayout()
        mid.setSpacing(14)
        cal_card = QFrame()
        cal_card.setObjectName("card")
        cl = QVBoxLayout(cal_card)
        self.cal_title = QLabel()
        self.cal_title.setObjectName("h2")
        self.calendar = MiniCalendar()
        self.cal_note = QLabel()
        self.cal_note.setObjectName("muted")
        self.cal_note.setWordWrap(True)
        cl.addWidget(self.cal_title)
        cl.addWidget(self.calendar, 1)
        cl.addWidget(self.cal_note)
        pol_card = QFrame()
        pol_card.setObjectName("card")
        pl = QVBoxLayout(pol_card)
        t = QLabel("Policy summary")
        t.setObjectName("h2")
        self.policy_text = QLabel()
        self.policy_text.setWordWrap(True)
        self.policy_text.setTextFormat(Qt.TextFormat.RichText)
        self.policy_text.setAlignment(Qt.AlignmentFlag.AlignTop)
        pl.addWidget(t)
        pl.addWidget(self.policy_text, 1)
        mid.addWidget(cal_card, 2)
        mid.addWidget(pol_card, 3)
        lay.addLayout(mid)

        ch = QGridLayout()
        ch.setSpacing(14)
        self.c_week = StackedBarChart("S1 / S2 / S3 head-count by Monday week")
        self.c_team = HBarChart("Assigned working days by team / location", stacked=True)
        self.c_gap = HBarChart("Staffing gaps vs targets (head-count units)", stacked=False, unit="short")
        self.c_gap.color_code = "S2"
        self.c_bal = HistogramChart("Rotation balance (employees by weeks per shift)")
        for i, c in enumerate((self.c_week, self.c_team, self.c_gap, self.c_bal)):
            f = QFrame()
            f.setObjectName("card")
            fl = QVBoxLayout(f)
            fl.setContentsMargins(4, 4, 4, 4)
            fl.addWidget(c)
            ch.addWidget(f, i // 2, i % 2)
        lay.addLayout(ch)
        lay.addStretch(1)

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        s = self.win.session
        info = month_info(s.year, s.month)
        imp = s.imported
        self.subtitle.setText(f"{info.label}  |  " + (f"{imp.source_name} ({len(imp.employees)} employees)" if imp
                                                      else "No workbook imported yet"))
        self.cal_title.setText(f"{info.label} calendar")
        self.calendar.set_info(info)
        self.cal_note.setText(
            f"{info.days} days = {info.workdays} weekdays + {info.weekend_days} weekend days; "
            f"{len(info.weeks)} Monday-based week blocks"
            + (" (first week partial)" if info.weeks[0].is_partial else "")
            + (f"; leap year, February has {info.days} days" if info.is_leap and info.month == 2 else ""))
        r = s.roster
        c = self.cards
        c["calendar_days"].set_value(info.days)
        c["working_days"].set_value(info.workdays)
        c["weekend_days"].set_value(info.weekend_days)
        c["weeks"].set_value(len(info.weeks))
        if imp:
            c["employees"].set_value(len(imp.employees))
            c["teams"].set_value(len(imp.teams))
            c["locations"].set_value(len(imp.locations))
        else:
            for k in ("employees", "teams", "locations"):
                c[k].set_value(None)
        if r is not None:
            k = analytics.kpis(r)
            c["planned"].set_value(f"{k['planned_assignments']:,}")
            cov = k["coverage_pct"]
            c["coverage"].set_value(None if cov is None else f"{cov:.1f}%",
                                    f"{k['shortage_units']} head-count unit(s) short" if cov is not None else "no targets")
            c["rotation"].set_value(k["non_cyclic_transitions"], "weekly moves that are not S1>S2>S3>S1")
            rows = analytics.coverage_rows(r)
            self._fill_team_filter(r)
            self.c_week.set_data([(f"{m:%d %b}", v) for m, v in analytics.weekly_distribution(r, self._team())])
            self.c_team.set_rows(analytics.team_distribution(r))
            gaps = analytics.staffing_gap_summary(rows)
            self.c_gap.set_rows([(g, (v,)) for g, v in gaps if v > 0],
                                "No staffing gaps: every soft target is met" if r else None)
            self.c_bal.set_balance(analytics.rotation_balance(r))
        else:
            for k in ("planned", "coverage", "rotation"):
                c[k].set_value(None)
            self.c_week.set_data([])
            self._fill_team_filter(None)
            self.c_team.set_rows([])
            self.c_gap.set_rows([], "N/A - no roster generated yet")
            self.c_bal.set_balance({})
        self._banner()
        self._steps()
        self.policy_text.setText(self._policy_html())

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
                [f"Week of {m:%d %b}" for m in mondays] + ["S1 days", "S2 days", "S3 days"]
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
            for k, key in enumerate(("s1", "s2", "s3")):
                it = QTableWidgetItem(str(row[key]))
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                t.setItem(i, 5 + len(mondays) + k, it)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        label = self._team() or "all teams"
        self.team_note.setText(f"{len(rows)} employee(s) in {label}. Each week column shows the one shift "
                               f"(S1/S2/S3) that person works that Monday-week; day counts are for {r.info.label}.")

    def _steps(self) -> None:
        s = self.win.session
        done = [s.imported is not None and s.imported.can_schedule, s.imported is not None,
                s.roster is not None and not s.is_stale, bool(s.roster is not None and not s.unsaved and s.saved_path)]
        active = next((i for i, d in enumerate(done) if not d), 3)
        for i, lab in enumerate(self.step_labels):
            text = lab.text().split("  ", 1)[-1].replace("✓ ", "")
            mark = "✓ " if done[i] and i != active else ""
            lab.setText(f"{mark}{i + 1}  {text}")
            lab.setStyleSheet("font-weight:700;" if i == active else "")
        self.cta.setText(("Import Excel", "Select Month & Year", "Generate Roster", "Download Excel")[active]
                         if active > 0 or not done[0] else "Generate Roster")
        if active == 1:
            self.cta.setText("Generate Roster")
        if s.is_stale:
            self.cta.setText("Regenerate Roster")
        elif s.roster is not None:
            self.cta.setText("Download Excel")
        elif s.imported is None:
            self.cta.setText("Import Excel")
        else:
            self.cta.setText("Generate Roster")

    def _banner(self) -> None:
        s = self.win.session
        res = s.result
        if s.imported and s.imported.errors:
            self.banner.show_message("error", f"{len(s.imported.errors)} import error(s). Fix the workbook or the column "
                                              "mapping on the Import page - invalid rows are never scheduled silently.")
        elif s.is_stale:
            self.banner.show_message("warn", "The month or policy changed after this roster was generated. "
                                             "The roster is STALE: regenerate before exporting.")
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
            rows.append(("Weekend policy", "Roster-date weekend (Sat/Sun cells WO)"))
        if p.weekend_policy == WeekendPolicy.ROSTER_DATE:
            rows.append(("Friday S2 warning", "<b>Friday S2 ends Saturday 00:30</b> - not a fully work-free Saturday"))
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
