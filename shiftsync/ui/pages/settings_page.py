from __future__ import annotations

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from ...domain.policies import (
    AnchorStrategy,
    FridayMode,
    PoolBy,
    RotationMode,
    SchedulingPolicy,
    Strategy,
    WeekendPolicy,
)
from ...domain.shift import SHIFT_DEFS, Shift, elapsed_hours, get_tz, interval_for
from ...scheduling.diagnostics import policy_conflict_diagnostics
from ...services.generate import propose_allocation
from ..widgets.cards import Banner

ZONES = ["Asia/Kolkata", "UTC", "Europe/London", "Europe/Berlin", "America/New_York", "America/Los_Angeles",
         "Asia/Singapore", "Asia/Dubai", "Australia/Sydney"]


def _enum(cls, value):
    """Qt returns str-based enums as plain str from QComboBox.currentData(); restore the real enum member."""
    return None if value is None else cls(value)


class SettingsPage(QWidget):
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
        lay.setSpacing(12)
        h = QLabel("Settings")
        h.setObjectName("h1")
        lay.addWidget(h)
        sub = QLabel("Review the policy choices below before generating. Every control changes real scheduling behaviour; "
                     "changing any of them marks an existing roster stale. Settings live only in this session.")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        lay.addWidget(sub)
        self.banner = Banner()
        lay.addWidget(self.banner)
        self.diag = QLabel()
        self.diag.setWordWrap(True)
        self.diag.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.diag)

        # ---- weekend
        g1 = QGroupBox("Weekend policy (required)")
        f1 = QFormLayout(g1)
        self.weekend = QComboBox()
        self.weekend.addItem("- Select a weekend policy -", None)
        self.weekend.addItem("A) Strict calendar weekend - Sat 00:00 to Mon 00:00 work-free (recommended)", WeekendPolicy.STRICT_CALENDAR)
        self.weekend.addItem("B) Roster-date weekend - Friday S2 may end Saturday 00:30", WeekendPolicy.ROSTER_DATE)
        self.ack = QCheckBox("I acknowledge Friday S2 ends Saturday 00:30, so Saturday is not fully work-free")
        self.friday = QComboBox()
        self.friday.addItem("No Friday S2 (S2 weeks are infeasible)", FridayMode.NONE)
        self.friday.addItem("Approved alternate Friday evening timing (S2A)", FridayMode.ALTERNATE)
        self.friday.addItem("Approved Friday exemption (XO off on Friday)", FridayMode.EXEMPT)
        self.alt_end = QTimeEdit(QTime(23, 45))
        self.alt_end.setDisplayFormat("HH:mm")
        f1.addRow("Weekend interpretation", self.weekend)
        f1.addRow("", self.ack)
        f1.addRow("Friday S2 rule (strict only)", self.friday)
        f1.addRow("Alternate Friday S2 ends at", self.alt_end)
        lay.addWidget(g1)

        # ---- rotation
        g2 = QGroupBox("Rotation and allocation")
        f2 = QFormLayout(g2)
        self.rotation = QComboBox()
        self.rotation.addItem("Flexible fair - prefer next shift, never repeat (recommended)", RotationMode.FLEXIBLE_FAIR)
        self.rotation.addItem("Strict cycle - exactly S1 → S2 → S3 → S1", RotationMode.STRICT_CYCLE)
        self.overflow = QComboBox()
        self.overflow.addItem("S3 Night (default)", Shift.S3)
        self.overflow.addItem("S2 Evening", Shift.S2)
        self.anchor_strategy = QComboBox()
        self.anchor_strategy.addItem("Absolute anchor Monday (continuity)", AnchorStrategy.ABSOLUTE)
        self.anchor_strategy.addItem("Start of planning month (initial S1/S2 priority)", AnchorStrategy.BASE_MONDAY)
        self.anchor_date = QComboBox()
        self.pool = QComboBox()
        self.pool.addItem("Team + location pools (no borrowing between locations)", PoolBy.TEAM_LOCATION)
        self.pool.addItem("Whole team pool (explicit team-level coverage)", PoolBy.TEAM)
        self.strategy = QComboBox()
        self.strategy.addItem("Automatic (round robin when simple, else solver)", Strategy.AUTO)
        self.strategy.addItem("Deterministic round robin only", Strategy.ROUND_ROBIN)
        self.strategy.addItem("Constraint solver (OR-Tools, offline)", Strategy.CP_SAT)
        f2.addRow("Rotation mode", self.rotation)
        f2.addRow("Overflow shift (residual employees)", self.overflow)
        f2.addRow("Anchor strategy", self.anchor_strategy)
        self.anchor_date.addItem("2020-01-06 (documented default Monday)", "2020-01-06")
        f2.addRow("Anchor Monday", self.anchor_date)
        f2.addRow("Pooling", self.pool)
        f2.addRow("Strategy", self.strategy)
        lay.addWidget(g2)

        # ---- rest / hours
        g3 = QGroupBox("Rest, hours and solver")
        f3 = QFormLayout(g3)
        self.chk_rest = QCheckBox("Enforce minimum rest between shifts")
        self.rest = QDoubleSpinBox()
        self.rest.setRange(0, 72)
        self.rest.setSuffix(" h")
        self.rest.setValue(11)
        self.chk_hours = QCheckBox("Enforce maximum elapsed hours per week")
        self.hours = QDoubleSpinBox()
        self.hours.setRange(1, 168)
        self.hours.setSuffix(" h")
        self.hours.setValue(48)
        self.tz = QComboBox()
        self.tz.setEditable(True)
        self.tz.addItems(ZONES)
        self.limit = QSpinBox()
        self.limit.setRange(1, 3600)
        self.limit.setSuffix(" s per pool")
        self.limit.setValue(30)
        self.determ = QCheckBox("Reproducible solve (single worker, fixed seed)")
        self.determ.setChecked(True)
        note = QLabel("Rest and hour limits are organisational settings, not statutory compliance. Elapsed shift hours "
                      "are used; paid hours and breaks are not modelled.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        f3.addRow(self.chk_rest, self.rest)
        f3.addRow(self.chk_hours, self.hours)
        f3.addRow("Time zone (IANA)", self.tz)
        f3.addRow("Solver time limit", self.limit)
        f3.addRow(self.determ)
        f3.addRow(note)
        lay.addWidget(g3)

        # ---- exceptions
        g4 = QGroupBox("Approved exceptions")
        f4 = QFormLayout(g4)
        self.repeat = QPlainTextEdit()
        self.repeat.setPlaceholderText("Employee IDs allowed to repeat a shift in consecutive weeks (comma separated)")
        self.repeat.setFixedHeight(60)
        f4.addRow("Repeat-shift exceptions", self.repeat)
        lay.addWidget(g4)

        # ---- shift times + coverage + proposal
        g5 = QGroupBox("Shift timings (fixed, displayed for reference)")
        l5 = QVBoxLayout(g5)
        self.times = QTableWidget(0, 5)
        self.times.setHorizontalHeaderLabels(["Code", "Name", "Start", "End", "Elapsed"])
        self.times.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.times.verticalHeader().setVisible(False)
        self.times.setMaximumHeight(130)
        l5.addWidget(self.times)
        lay.addWidget(g5)

        g6 = QGroupBox("Proposed head-count per team / location (balanced base week, before generation)")
        l6 = QVBoxLayout(g6)
        self.proposal = QTableWidget(0, 7)
        self.proposal.setHorizontalHeaderLabels(["Team / location", "Employees", "S1", "S2", "S3",
                                                 "Strict-rotation counts over 3 weeks", "Note"])
        self.proposal.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.proposal.verticalHeader().setVisible(False)
        self.proposal.horizontalHeader().setStretchLastSection(True)
        self.proposal.setMinimumHeight(170)
        self.cov_note = QLabel()
        self.cov_note.setObjectName("muted")
        self.cov_note.setWordWrap(True)
        l6.addWidget(self.proposal)
        l6.addWidget(self.cov_note)
        lay.addWidget(g6)
        lay.addStretch(1)

        for cb in (self.weekend, self.friday, self.rotation, self.overflow, self.anchor_strategy, self.anchor_date,
                   self.pool, self.strategy):
            cb.currentIndexChanged.connect(self._changed)
        for w in (self.ack, self.chk_rest, self.chk_hours, self.determ):
            w.toggled.connect(self._changed)
        for w in (self.rest, self.hours, self.limit):
            w.valueChanged.connect(self._changed)
        self.alt_end.timeChanged.connect(self._changed)
        self.tz.currentTextChanged.connect(self._changed)
        self.repeat.textChanged.connect(self._changed)
        self._loading = False
        self._fill_times()

    # ------------------------------------------------------------------
    def load_policy(self, p: SchedulingPolicy) -> None:
        self._loading = True
        self.weekend.setCurrentIndex(self.weekend.findData(p.weekend_policy))
        self.ack.setChecked(p.acknowledge_roster_date_carryover)
        self.friday.setCurrentIndex(self.friday.findData(p.friday_mode))
        self.alt_end.setTime(QTime(p.friday_alt_end.hour, p.friday_alt_end.minute))
        self.rotation.setCurrentIndex(self.rotation.findData(p.rotation_mode))
        self.overflow.setCurrentIndex(self.overflow.findData(p.overflow_shift))
        self.anchor_strategy.setCurrentIndex(self.anchor_strategy.findData(p.anchor_strategy))
        iso = p.anchor_date.isoformat()
        if self.anchor_date.findData(iso) < 0:
            self.anchor_date.addItem(f"{iso} (from workbook)", iso)
        self.anchor_date.setCurrentIndex(self.anchor_date.findData(iso))
        self.pool.setCurrentIndex(self.pool.findData(p.pool_by))
        self.strategy.setCurrentIndex(self.strategy.findData(p.strategy))
        self.chk_rest.setChecked(p.min_rest_hours is not None)
        self.rest.setValue(p.min_rest_hours if p.min_rest_hours is not None else 11)
        self.chk_hours.setChecked(p.max_weekly_hours is not None)
        self.hours.setValue(p.max_weekly_hours if p.max_weekly_hours is not None else 48)
        self.tz.setCurrentText(p.timezone)
        self.limit.setValue(int(p.solver_time_limit_s))
        self.determ.setChecked(p.deterministic)
        self.repeat.setPlainText(", ".join(sorted(p.repeat_exceptions)))
        self._loading = False
        self._enable()

    def collect(self) -> SchedulingPolicy:
        from datetime import date, time
        return SchedulingPolicy(
            weekend_policy=_enum(WeekendPolicy, self.weekend.currentData()),
            acknowledge_roster_date_carryover=self.ack.isChecked(),
            friday_mode=_enum(FridayMode, self.friday.currentData()) or FridayMode.NONE,
            friday_alt_end=time(self.alt_end.time().hour(), self.alt_end.time().minute()),
            rotation_mode=_enum(RotationMode, self.rotation.currentData()),
            overflow_shift=_enum(Shift, self.overflow.currentData()),
            anchor_strategy=_enum(AnchorStrategy, self.anchor_strategy.currentData()),
            anchor_date=date.fromisoformat(self.anchor_date.currentData()),
            pool_by=_enum(PoolBy, self.pool.currentData()),
            min_rest_hours=self.rest.value() if self.chk_rest.isChecked() else None,
            max_weekly_hours=self.hours.value() if self.chk_hours.isChecked() else None,
            timezone=self.tz.currentText().strip() or "Asia/Kolkata",
            repeat_exceptions=frozenset(x.strip() for x in self.repeat.toPlainText().replace("\n", ",").split(",") if x.strip()),
            strategy=_enum(Strategy, self.strategy.currentData()),
            solver_time_limit_s=float(self.limit.value()),
            deterministic=self.determ.isChecked(),
        )

    def _enable(self) -> None:
        wp = self.weekend.currentData()
        self.ack.setEnabled(wp == WeekendPolicy.ROSTER_DATE)
        self.friday.setEnabled(wp == WeekendPolicy.STRICT_CALENDAR)
        self.alt_end.setEnabled(wp == WeekendPolicy.STRICT_CALENDAR and self.friday.currentData() == FridayMode.ALTERNATE)
        self.rest.setEnabled(self.chk_rest.isChecked())
        self.hours.setEnabled(self.chk_hours.isChecked())
        self.anchor_date.setEnabled(self.anchor_strategy.currentData() == AnchorStrategy.ABSOLUTE)

    def _changed(self, *_a) -> None:
        if self._loading:
            return
        self._enable()
        try:
            self.win.session.set_policy(self.collect())
        except ValueError:
            return
        self.win.policy_changed()

    def _fill_times(self) -> None:
        self.times.setRowCount(0)
        tz = get_tz("Asia/Kolkata")
        from datetime import date
        for sh, df in SHIFT_DEFS.items():
            iv = interval_for(date(2026, 1, 5), sh.value, tz)
            r = self.times.rowCount()
            self.times.insertRow(r)
            for c, v in enumerate((sh.value, df.label, f"{df.start:%H:%M}", f"{df.end:%H:%M}" + (" (+1 day)" if df.ends_next_day else ""),
                                   f"{elapsed_hours(*iv):.2f} h")):
                self.times.setItem(r, c, QTableWidgetItem(v))

    def refresh(self) -> None:
        s = self.win.session
        self.load_policy(s.policy)
        problems = s.policy.problems()
        diags = policy_conflict_diagnostics(s.policy)
        parts = []
        for d in diags:
            colour = {"ERROR": "#c0392b", "WARNING": "#b26a00", "INFO": "#566177"}[d.severity.value]
            parts.append(f"<p><b style='color:{colour}'>{d.severity.value}</b> {d.message}"
                         + (f"<br><i>{d.hint}</i>" if d.hint else "") + "</p>")
        self.diag.setText("".join(parts))
        if problems:
            self.banner.show_message("warn", " ".join(problems))
        else:
            self.banner.show_message("ok", "Policy complete - ready to generate.")
        imp = s.imported
        self.proposal.setRowCount(0)
        if imp and imp.employees:
            for row in propose_allocation(imp.employees, s.policy):
                r = self.proposal.rowCount()
                self.proposal.insertRow(r)
                prev = " → ".join("/".join(map(str, c)) for c in row["rotation_preview"])
                label = row["team"] if row["location"] == "*" else f"{row['team']} / {row['location']}"
                for c, v in enumerate((label, row["employees"], row["S1"], row["S2"], row["S3"], prev, row["note"])):
                    it = QTableWidgetItem(str(v))
                    if 1 <= c <= 4:
                        it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.proposal.setItem(r, c, it)
            self.proposal.resizeColumnsToContents()
            self.proposal.horizontalHeader().setStretchLastSection(True)
            self.cov_note.setText(
                f"Coverage rules from the workbook's Coverage sheet: {len(imp.coverage.rules)}. "
                "Targets are soft; hard minimum/maximum values reject a roster that breaks them. "
                "Edit the Coverage sheet in the workbook and re-import to change them." if imp.coverage.rules else
                "No Coverage sheet: the balanced proposal above is used as the soft target "
                "(remainder to S1, then S2). Under strict rotation these counts rotate weekly.")
        else:
            self.cov_note.setText("Import a workbook to see the proposed allocation.")
        _ = QHBoxLayout
