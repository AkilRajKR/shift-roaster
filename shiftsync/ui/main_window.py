"""Main application window: sidebar, top bar, pages and the background-job orchestration."""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl, Slot
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, APP_TAGLINE, __version__
from ..scheduling.calendar_utils import MAX_YEAR, MIN_YEAR
from ..services import agents
from ..services.assistant import HELP, Action, Reply
from ..services.export import (
    EXPORT_KINDS,
    ExportRefused,
    default_filename,
    export_diagnostics,
    export_import_errors,
    export_monthly,
    report_filename,
)
from ..services.serialize import SerializeError
from ..services.session import HistoryConflict, Session
from . import theme
from .icons import logo_icon, make_icon
from .pages.overview import OverviewPage
from .pages.roster_page import RosterPage
from .pages.settings_page import SettingsPage
from .widgets.adjust_dialog import EmployeeAdjustDialog
from .widgets.agent_dialogs import AutopilotDialog, LeaveDeskDialog, PreflightDialog
from .widgets.assistant_panel import AssistantPanel
from .widgets.lifecycle_dialogs import MonthPickDialog
from .widgets.policy_dialog import WeekendPolicyDialog
from .widgets.report_dialog import ReportDialog
from .workers.workers import CallWorker, ExportWorker, GenerateWorker, ImportWorker, Job

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]
HELP_HTML = """
<h2>ShiftFlow - quick help</h2>
<ol>
<li><b>Choose workbook</b> - pick the .xlsx with your employees (Team, Employee Name, ID, Location, Phone Number).
Columns are recognised automatically. The file is read-only and never uploaded.</li>
<li><b>Select the month</b> in the top bar, then <b>Generate Roster</b>. Shifts rotate S1 &rarr; S2 &rarr; S3 each week inside each
team; an independent validator checks every rule first.</li>
<li>Once a roster exists the top bar offers: <b>New Roster</b> (next month, a different month, a new Excel file, or regenerate this
month), <b>Regenerate</b>, <b>View Monthly Report</b> and <b>Export</b> (roster, analytical report, or both).</li>
<li><b>Saved rosters</b> (top bar) reopens a month you saved before. Exporting also saves; <b>Export &gt; Save to saved rosters</b>
saves without exporting. The badge shows Unsaved, Saved or Modified.</li>
<li><b>Overview</b> shows the month's key figures, charts, coverage heatmap, Smart Fix and fairness. <b>Monthly Roster</b>
is the day-by-day grid: right-click cells to set a shift or leave; Ctrl+Z / Ctrl+Y undo and redo.</li>
<li><b>Leave &amp; fixed shifts</b> (sidebar) sets a fixed shift, start/end dates or planned leave for a person; then Regenerate.
Approved manual changes are kept when they still follow the rules.</li>
</ol>
<p><b>Timing</b>: S1 09:00-18:15 &middot; S2 15:15-00:30 (+1 day) &middot; S3 00:15-09:30, each 9h15. A Friday S2 includes the
extra half hour on Saturday (00:00-00:30); hours are counted on the day a shift starts. Weekly hours are capped at 48.</p>
<p><b>Codes</b>: WO weekly off &middot; LV leave &middot; NA not employed &middot; S2A Friday alternate evening &middot; XO approved
exception off.</p>
<p>Everything runs offline in this one process: no AI, no network. Saved rosters are plain files in a folder on this computer
(they contain employee names and phone numbers; delete the folder to forget them).</p>
"""


PAGE_OVERVIEW, PAGE_ROSTER, PAGE_SETTINGS = 0, 1, 2


class MainWindow(QMainWindow):
    def __init__(self, app: QApplication | None = None, theme_mode: str = "system"):
        super().__init__()
        self.app = app or QApplication.instance()
        self.session = Session()
        self.theme_mode = theme_mode
        self._job: Job | None = None
        self._job_cb = None
        self.report_dialog: ReportDialog | None = None
        self._autopilot: dict | None = None  # options while the month autopilot waits for its roster
        self._failed = None  # last generation that produced no roster while another roster stayed on screen
        self.setWindowTitle(f"{APP_NAME} - {APP_TAGLINE}")
        self.setWindowIcon(logo_icon())
        self.resize(1360, 860)
        self.setMinimumSize(1100, 640)
        self.setAcceptDrops(True)

        root = QWidget()
        self.setCentralWidget(root)
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        # ---------------------------------------------------------- sidebar
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(190)
        sv = QVBoxLayout(self.sidebar)
        sv.setContentsMargins(12, 14, 12, 12)
        sv.setSpacing(4)
        brand = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(logo_icon(34).pixmap(34, 34))
        name = QLabel(APP_NAME)
        name.setObjectName("brand")
        brand.addWidget(logo)
        brand.addWidget(name)
        brand.addStretch(1)
        sv.addLayout(brand)
        tag = QLabel(APP_TAGLINE)
        tag.setObjectName("tagline")
        tag.setWordWrap(True)
        sv.addWidget(tag)
        sv.addSpacing(14)
        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: list[tuple[QPushButton, str]] = []
        for i, (label, icon) in enumerate((("Overview", "overview"), ("Monthly Roster", "calendar"))):
            b = QPushButton(label)
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setIconSize(QSize(18, 18))
            b.setAccessibleName(f"Navigate to {label}")
            b.setShortcut(QKeySequence(f"Ctrl+{i + 1}"))
            self.nav_group.addButton(b, i)
            self.nav_buttons.append((b, icon))
            sv.addWidget(b)
        sv.addStretch(1)
        ver = QLabel(f"v{__version__}  |  offline")
        ver.setObjectName("sideNote")
        sv.addWidget(ver)
        h.addWidget(self.sidebar)

        # --------------------------------------------------------- right side
        right = QVBoxLayout()
        right.setSpacing(0)
        h.addLayout(right, 1)
        top = QFrame()
        top.setObjectName("topbar")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(16, 8, 16, 8)
        tl.setSpacing(8)
        self.btn_prev = QPushButton("◀")
        self.btn_prev.setObjectName("icon")
        self.btn_prev.setAccessibleName("Previous month")
        self.btn_next = QPushButton("▶")
        self.btn_next.setObjectName("icon")
        self.btn_next.setAccessibleName("Next month")
        self.cb_month = QComboBox()
        self.cb_month.addItems(MONTHS)
        self.cb_month.setAccessibleName("Month")
        self.sp_year = QSpinBox()
        self.sp_year.setRange(MIN_YEAR, MAX_YEAR)
        self.sp_year.setAccessibleName("Year")
        self.sp_year.setToolTip(f"Supported years {MIN_YEAR}-{MAX_YEAR}")
        self.sp_year.setKeyboardTracking(False)
        self.lbl_file = QLabel("No workbook")
        self.lbl_file.setObjectName("muted")
        self.btn_choose = QPushButton("Choose workbook")
        self.btn_choose.setAccessibleName("Choose workbook: opens a file picker for your employee Excel file")
        self.btn_choose.setToolTip("Open the file picker and select your employee Excel workbook")
        self.btn_settings = QPushButton("Settings")
        self.btn_settings.setToolTip("Weekend policy, rotation, rest and weekly-hour limits")
        self.btn_adjust = QPushButton("Leave && fixed shifts")
        self.btn_adjust.setAccessibleName("Team and employee adjustments: leave, fixed shift, start and end dates")
        self.btn_adjust.setToolTip("Set planned leave, a fixed shift or start/end dates for a person (team first, then employee)")
        self.btn_generate = QPushButton("Generate Roster")
        self.btn_generate.setObjectName("primary")
        self.btn_choose = QPushButton("Change file")
        self.btn_choose.setObjectName("secondary")
        self.btn_choose.setAccessibleName("Change file: import a different employee workbook")
        self.btn_choose.setToolTip("Import a different employee workbook")
        self.btn_history = QPushButton("Saved rosters")
        self.btn_history.setAccessibleName("Saved rosters: open a previously saved month")
        self.btn_history.setToolTip("Open, review, edit or export a roster you saved earlier")
        self.history_menu = QMenu(self.btn_history)
        self.btn_history.setMenu(self.history_menu)
        self.history_menu.aboutToShow.connect(self._fill_history_menu)
        self.lbl_badge = QLabel()
        self.lbl_badge.setAccessibleName("Roster save state")
        self.btn_newroster = QPushButton("New Roster")
        self.btn_newroster.setObjectName("secondary")
        self.btn_newroster.setAccessibleName("New Roster: start another scheduling run")
        self.btn_newroster.setToolTip("Start a new scheduling run: next month, another month, a new Excel file, or regenerate")
        self.new_menu = QMenu(self.btn_newroster)
        self.act_next = self.new_menu.addAction("Generate for Next Month", self.next_month)
        self.act_other = self.new_menu.addAction("Generate for a Different Month…", self.new_roster_other_month)
        self.act_newfile = self.new_menu.addAction("Generate Using a New Excel File…", self.new_roster_new_file)
        self.act_regen = self.new_menu.addAction("Regenerate Current Month", self.regenerate)
        self.btn_newroster.setMenu(self.new_menu)
        self.btn_regenerate = QPushButton("Regenerate")
        self.btn_regenerate.setObjectName("warn")
        self.btn_regenerate.setToolTip("Recalculate this month from the current employees and settings; approved manual changes "
                                       "are kept where they still follow the rules")
        self.btn_report = QPushButton("View Monthly Report")
        self.btn_report.setObjectName("info")
        self.btn_report.setToolTip("Open the full monthly report: shifts, locations, employees, weeks, compliance, comparison")
        self.btn_export = QPushButton("Export")
        self.btn_export.setObjectName("success")
        self.btn_export.setToolTip("Download the roster, the analytical report, or both as Excel")
        self.export_menu = QMenu(self.btn_export)
        self.export_acts = {}
        for kind, label in EXPORT_KINDS.items():
            self.export_acts[kind] = self.export_menu.addAction(label, lambda _checked=False, k=kind: self.export_monthly(k))
        self.export_menu.addSeparator()
        self.act_save_history = self.export_menu.addAction("Save to saved rosters", self.save_history)
        self.btn_export.setMenu(self.export_menu)
        self.btn_theme = QPushButton("Dark")
        self.btn_theme.setAccessibleName("Toggle light or dark theme")
        self.btn_help = QPushButton("Help")
        self.btn_help.setAccessibleName("Help")
        for w in (self.btn_prev, self.cb_month, self.sp_year, self.btn_next, self.btn_history):
            tl.addWidget(w)
        tl.addSpacing(12)
        self.lbl_file.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # yields space to the buttons
        tl.addWidget(self.lbl_file, 1)
        tl.addWidget(self.lbl_badge)
        for w in (self.btn_choose, self.btn_generate, self.btn_newroster, self.btn_regenerate, self.btn_report,
                  self.btn_export):
            tl.addWidget(w)
        # Rarely used actions live at the bottom of the sidebar so the top bar only shows what the current state needs.
        self.btn_assistant = QPushButton("Assistant")
        self.btn_assistant.setToolTip("Chat helper and task agents: leave desk, pre-flight check, month autopilot (Ctrl+J)")
        self.btn_assistant.setAccessibleName("Assistant: opens the chat helper and the task agents")
        for b in (self.btn_assistant, self.btn_settings, self.btn_adjust, self.btn_theme, self.btn_help):
            b.setObjectName("nav")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            sv.insertWidget(sv.count() - 1, b)
        right.addWidget(top)
        arc = QFrame()  # the shift arc: S1 sky, S2 amber, S3 violet
        arc.setObjectName("arcLine")
        arc.setFixedHeight(3)
        right.addWidget(arc)

        self.stack = QStackedWidget()
        self.p_overview = OverviewPage(self)
        self.p_roster = RosterPage(self)
        self.p_settings = SettingsPage(self)
        # Only Overview and Monthly Roster are in the sidebar; settings opens from a button.
        self.pages = [self.p_overview, self.p_roster, self.p_settings]
        for p in self.pages:
            self.stack.addWidget(p)
        right.addWidget(self.stack, 1)
        self.assistant = AssistantPanel(self)
        h.addWidget(self.assistant)

        # ------------------------------------------------------- status bar
        sb = self.statusBar()
        self.lbl_status = QLabel("Ready")
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.progress.hide()
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.hide()
        self.btn_cancel.clicked.connect(self.cancel_job)
        sb.addWidget(self.lbl_status, 1)
        sb.addPermanentWidget(self.progress)
        sb.addPermanentWidget(self.btn_cancel)

        # -------------------------------------------------------- wiring
        self.nav_group.idClicked.connect(self.stack.setCurrentIndex)
        self.stack.currentChanged.connect(self._page_changed)
        self.btn_prev.clicked.connect(lambda: self.change_month(-1))
        self.btn_next.clicked.connect(lambda: self.change_month(1))
        self.cb_month.activated.connect(lambda _i: self._month_year_edited())
        self.sp_year.valueChanged.connect(lambda _v: self._month_year_edited())
        self.btn_generate.clicked.connect(self.generate)
        self.btn_regenerate.clicked.connect(self.regenerate)
        self.btn_report.clicked.connect(self.view_report)
        QShortcut(QKeySequence("Ctrl+S"), self, activated=self.export_roster)
        self.btn_choose.clicked.connect(self.choose_file)
        self.btn_settings.clicked.connect(lambda: self.goto(PAGE_SETTINGS))
        self.btn_adjust.clicked.connect(self.open_adjustments)
        self.btn_theme.clicked.connect(self.toggle_theme)
        self.btn_help.clicked.connect(self.show_help)
        self.btn_assistant.clicked.connect(self.toggle_assistant)
        QShortcut(QKeySequence("Ctrl+J"), self, activated=self.toggle_assistant)
        QShortcut(QKeySequence("F1"), self, activated=self.show_help)

        self._sync_month_controls()
        self.apply_theme(theme_mode)
        self.nav_buttons[0][0].setChecked(True)
        self._fix_topbar_widths()
        self.refresh_all()

    def _fix_topbar_widths(self) -> None:
        """Never clip a top-bar button label (size hints depend on the active style sheet)."""
        for b in (self.btn_choose, self.btn_generate, self.btn_newroster, self.btn_regenerate, self.btn_report,
                  self.btn_export, self.btn_history):
            b.setMinimumWidth(0)
            b.setMinimumWidth(b.sizeHint().width() + 4)

    # =========================================================== theme/UI
    def apply_theme(self, mode: str) -> None:
        self.theme_mode = mode
        t = theme.apply_theme(self.app, mode)
        for b, icon in self.nav_buttons:
            b.setIcon(make_icon(icon, t.nav_text, 20))
        self.btn_theme.setText("Light" if t.name == "dark" else "Dark")
        self.btn_theme.setIcon(make_icon("sun" if t.name == "dark" else "moon", t.nav_text, 18))
        self.btn_help.setIcon(make_icon("help", t.nav_text, 18))
        self.btn_assistant.setIcon(make_icon("chat", t.nav_text, 18))
        if hasattr(self, "assistant"):
            self.assistant._render()
        self.refresh_all()

    def toggle_theme(self) -> None:
        self.apply_theme("light" if theme.tokens().name == "dark" else "dark")

    def show_help(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Help")
        dlg.resize(640, 520)
        v = QVBoxLayout(dlg)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(False)
        tb.setHtml(HELP_HTML)
        v.addWidget(tb)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(dlg.reject)
        bb.accepted.connect(dlg.accept)
        v.addWidget(bb)
        bb.button(QDialogButtonBox.StandardButton.Close).clicked.connect(dlg.close)
        dlg.exec()

    def goto(self, index: int) -> None:
        self.stack.setCurrentIndex(index)

    def _page_changed(self, i: int) -> None:
        if i < len(self.nav_buttons):
            self.nav_buttons[i][0].setChecked(True)
        else:  # settings is opened from a button: no sidebar entry is highlighted
            self.nav_group.setExclusive(False)
            for b, _ in self.nav_buttons:
                b.setChecked(False)
            self.nav_group.setExclusive(True)
        self.pages[i].refresh()

    # ============================================================ refresh
    BADGE_ROLE = {"Saved": "success", "Unsaved": "warn", "Modified": "info"}

    def refresh_all(self) -> None:
        """Every control follows the session state: nothing irrelevant is shown, nothing relevant is hidden."""
        s = self.session
        st = s.roster_state  # none | imported | generated | historical
        busy = self._job is not None
        has_roster = st in ("generated", "historical")
        n = len(s.imported.employees) if s.imported else 0
        if st == "historical":
            self.lbl_file.setText(f"Saved roster  |  {n} employees")
        elif s.imported:
            self.lbl_file.setText(
                f"{s.path.name if s.path else s.imported.source_name}  |  {n} employees"
                + (f"  |  {len(s.imported.errors)} errors" if s.imported.errors else ""))
        else:
            self.lbl_file.setText("No workbook")
        self.btn_choose.setVisible(st == "imported")
        self.btn_generate.setVisible(st in ("none", "imported"))
        for w in (self.btn_newroster, self.btn_regenerate, self.btn_report, self.btn_export, self.lbl_badge):
            w.setVisible(has_roster)
        self.btn_adjust.setVisible(s.imported is not None)
        self.btn_history.setVisible(bool(s.store.list()))
        can_fix = bool(s.imported and s.imported.errors and s.imported.fixable)
        self.btn_generate.setEnabled(bool(s.imported and (s.imported.can_schedule or can_fix)) and not busy)
        self.btn_adjust.setEnabled(bool(s.imported and s.imported.employees) and not busy)
        self.btn_newroster.setEnabled(not busy)
        self.btn_regenerate.setEnabled(bool(s.imported and s.imported.can_schedule) and not busy)
        self.btn_report.setEnabled(has_roster and not busy)
        self.btn_export.setEnabled(has_roster and not busy)
        self.export_acts["roster"].setEnabled(s.can_export)
        self.export_acts["complete"].setEnabled(s.can_export)
        self.export_acts["report"].setEnabled(has_roster and not s.is_stale)
        self.act_save_history.setEnabled(has_roster and s.save_state != "Saved" and not s.is_stale)
        self.act_next.setEnabled(has_roster and not s.is_stale)
        if has_roster:
            state = s.save_state
            role = theme.roles()[self.BADGE_ROLE[state]]
            bg, fg = role.soft, role.soft_text
            self.lbl_badge.setText(state)
            self.lbl_badge.setStyleSheet(f"background:{bg}; color:{fg}; border:1px solid {role.soft_border}; border-radius:9px; padding:2px 10px; font-weight:650;")
            self.lbl_badge.setToolTip({"Saved": "Identical to the copy in Saved rosters",
                                       "Unsaved": "Not in Saved rosters yet (Export ▸ Save to saved rosters)",
                                       "Modified": "Changed since it was saved"}[state])
        self.btn_generate.setText("Fix all && Generate" if can_fix else "Generate Roster")
        self.btn_generate.setToolTip("Fixes duplicate IDs and other row problems automatically (listed in the validation "
                                     "report), then generates the roster" if can_fix else "")
        self.assistant.refresh()
        self._fix_topbar_widths()
        title = f"{APP_NAME} {__version__}"
        if has_roster:
            title += f" - {s.roster.info.first:%B %Y} ({s.save_state.lower()})"
        if s.is_stale:
            title += " (STALE)"
        self.setWindowTitle(title)
        self.pages[self.stack.currentIndex()].refresh()
        if self.report_dialog is not None and self.report_dialog.isVisible():
            self.report_dialog.refresh()

    def _sync_month_controls(self) -> None:
        self.cb_month.blockSignals(True)
        self.sp_year.blockSignals(True)
        self.cb_month.setCurrentIndex(self.session.month - 1)
        self.sp_year.setValue(self.session.year)
        self.cb_month.blockSignals(False)
        self.sp_year.blockSignals(False)

    def change_month(self, delta: int) -> None:
        try:
            self.session.shift_month(delta)
        except ValueError as exc:
            QMessageBox.warning(self, "Month", str(exc))
        self._sync_month_controls()
        self.refresh_all()

    def _month_year_edited(self) -> None:
        try:
            self.session.set_month(self.sp_year.value(), self.cb_month.currentIndex() + 1)
        except ValueError as exc:
            QMessageBox.warning(self, "Month", str(exc))
        self._sync_month_controls()
        self.refresh_all()

    def policy_changed(self) -> None:
        self.refresh_overview_only()
        self.refresh_all_but_settings()

    def refresh_overview_only(self) -> None:
        self.btn_generate.setText("Regenerate Roster" if self.session.is_stale else "Generate Roster")

    def refresh_all_but_settings(self) -> None:
        s = self.session
        self.setWindowTitle(f"{APP_NAME} {__version__}" + (" (STALE)" if s.is_stale else ""))
        banner = self.p_settings.banner
        probs = s.policy.problems()
        if probs:
            banner.show_message("warn", " ".join(probs))
        else:
            banner.show_message("ok", "Policy complete - ready to generate.")
        from ..scheduling.diagnostics import policy_conflict_diagnostics
        parts = []
        for d in policy_conflict_diagnostics(s.policy):
            colour = {"ERROR": "#c0392b", "WARNING": "#b26a00", "INFO": "#566177"}[d.severity.value]
            parts.append(f"<p><b style='color:{colour}'>{d.severity.value}</b> {d.message}"
                         + (f"<br><i>{d.hint}</i>" if d.hint else "") + "</p>")
        self.p_settings.diag.setText("".join(parts))

    # ============================================================== dialogs
    def confirm(self, title: str, text: str, yes: str = "Continue") -> bool:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(text)
        box.setIcon(QMessageBox.Icon.Question)
        ok = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is ok

    def error(self, title: str, text: str) -> None:
        QMessageBox.critical(self, title, text)

    def confirm_discard(self) -> bool:
        """Before anything replaces the roster on screen: offer to keep it. True = it is safe to continue."""
        s = self.session
        if not s.has_unsaved_roster:
            return True
        when = s.roster.info.first.strftime("%B %Y") if s.roster else "this month"
        box = QMessageBox(self)
        box.setWindowTitle("Keep this roster?")
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(f"The {when} roster has changes that are not saved or exported.")
        box.setInformativeText("Save it to Saved rosters (stays on this computer) or export it to Excel first. "
                               "Otherwise it is discarded when you continue.")
        save = box.addButton("Save to saved rosters", QMessageBox.ButtonRole.AcceptRole)
        exp = box.addButton("Export Excel…", QMessageBox.ButtonRole.ActionRole)
        disc = box.addButton("Continue without saving", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save:
            return self.save_history()
        if clicked is exp:
            self.export_roster()
            return not s.has_unsaved_roster and self._job is None
        return clicked is disc

    def save_history(self) -> bool:
        """Save the working roster to Saved rosters. A different saved roster of the same month needs confirmation
        (the replaced one stays recoverable in the archive folder)."""
        s = self.session
        if s.roster is None:
            return False
        try:
            try:
                meta = s.save_to_history()
            except HistoryConflict as c:
                m = c.meta
                if not self.confirm("Replace the saved roster?",
                                    f"A different roster for {m.label} is already saved ({m.employee_count} employees, "
                                    f"generated {m.generated_at[:10]}).\n\nThe old one is kept in the history archive "
                                    "folder and can be restored from there.", "Replace"):
                    return False
                meta = s.save_to_history(replace_existing=True)
        except (OSError, ValueError, SerializeError) as exc:
            self.error("Saving the roster", f"The roster could not be saved to Saved rosters: {exc}")
            return False
        self.lbl_status.setText(f"Saved {meta.label} to Saved rosters")
        self.refresh_all()
        return True

    def closeEvent(self, ev) -> None:
        if self._job is not None:
            self._job.worker.cancel()
        if not self.confirm_discard():
            ev.ignore()
            return
        if self._job is not None:
            self._job.cleanup()
        ev.accept()

    # ============================================================ drag/drop
    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() and any(u.toLocalFile().lower().endswith(".xlsx") for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:
        for u in e.mimeData().urls():
            if u.toLocalFile().lower().endswith(".xlsx"):
                self.load_file(u.toLocalFile())
                return

    # ============================================================== jobs
    def _start_job(self, worker, on_done, busy: str, cancellable: bool = True) -> None:
        if self._job is not None:
            return
        job = Job(worker, self)
        self._job = job
        self.lbl_status.setText(busy)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.btn_cancel.setVisible(cancellable)
        self.btn_cancel.setEnabled(True)
        self.btn_generate.setEnabled(False)
        self._job_cb = on_done
        # Bound slots of this (GUI-thread) QObject => queued delivery: the GUI is only touched from the GUI thread.
        worker.progress.connect(self._on_progress)
        worker.finished.connect(self._slot_finished)
        worker.failed.connect(self._job_failed)
        worker.cancelled.connect(self._job_cancelled)
        job.start()

    def start_background(self, worker, on_done, busy: str) -> bool:
        """Run analytics / what-if / filtered exports off the GUI thread. Returns False if another job is running."""
        if self._job is not None:
            return False
        self._start_job(worker, on_done, busy, cancellable=False)
        return True

    @Slot(object)
    def _slot_finished(self, result) -> None:
        cb, self._job_cb = self._job_cb, None
        self._job_done(cb, result)

    @Slot(str, float)
    def _on_progress(self, stage: str, frac: float) -> None:
        self.lbl_status.setText(stage)
        if frac < 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(frac * 1000))

    def _end_job(self) -> None:
        job, self._job = self._job, None
        self.progress.hide()
        self.btn_cancel.hide()
        if job:
            job.cleanup()
        self.refresh_all()

    def _job_done(self, cb, result) -> None:
        self._end_job()
        self.lbl_status.setText("Ready")
        cb(result)

    @Slot(str)
    def _job_failed(self, msg: str) -> None:
        self._end_job()
        self.lbl_status.setText("Failed")
        self.error("That did not work", msg)

    @Slot()
    def _job_cancelled(self) -> None:
        self._end_job()
        self.lbl_status.setText("Cancelled - no roster was produced")

    def cancel_job(self) -> None:
        if self._job:
            self._job.worker.cancel()
            self.btn_cancel.setEnabled(False)
            self.lbl_status.setText("Cancelling...")

    @property
    def busy(self) -> bool:
        return self._job is not None

    # =============================================================== import
    def choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose employee workbook", str(Path.home()),
                                              "Excel workbook (*.xlsx)")
        if path:
            self.load_file(path)

    def load_file(self, path: str, *, confirmed: bool = False, then_generate: bool = False) -> None:
        if self.busy or not (confirmed or self.confirm_discard()):
            return
        w = ImportWorker(path)
        self._start_job(w, lambda r: self._import_done(path, r, then_generate), "Importing workbook...", cancellable=False)

    def _import_done(self, path: str, result, then_generate: bool = False) -> None:
        insp, opts, res = result
        self.session.load_import(Path(path), insp, opts, res)
        self.p_settings.load_policy(self.session.policy)
        self.goto(PAGE_OVERVIEW)
        self.refresh_all()
        if res.errors:  # no blocking pop-up: the dashboard offers "Fix all & Generate" in one click
            self.lbl_status.setText(f"{len(res.errors)} problem(s) found in the workbook. "
                                    "Press Fix all & Generate to resolve them and continue.")
        if res.policy_found and res.meta.get("generatedfor"):
            self.lbl_status.setText(f"Workbook was generated for {res.meta['generatedfor']}; "
                                    f"selected month is {self.session.year}-{self.session.month:02d} - verify before generating.")
        elif then_generate and not res.errors and res.can_schedule:
            self.generate()

    # ===================================================== adjustments / restart
    def open_adjustments(self) -> None:
        """Team -> employee -> leave / fixed shift / start-end dates. Opens only on request."""
        if self.busy or self.session.imported is None or not self.session.imported.employees:
            self.error("Leave & fixed shifts", "Import a workbook first.")
            return
        dlg = EmployeeAdjustDialog(self)
        dlg.exec()
        if dlg.changed:
            self.lbl_status.setText("Employee settings changed" + (" - regenerate the roster to apply them"
                                                                    if self.session.roster is not None else ""))
        self.refresh_all()

    # ===================================================== New Roster menu
    def next_month(self) -> None:
        """New Roster > Generate for Next Month: carry employees and rotation history forward, then generate."""
        s = self.session
        if self.busy or s.roster is None or s.is_stale:
            return
        if not self.confirm_discard():
            return
        plan = s.next_month_plan()
        self._after_plan(plan)
        self.generate()

    def new_roster_other_month(self) -> None:
        """New Roster > Generate for a Different Month."""
        s = self.session
        if self.busy or s.roster is None or s.is_stale:
            return
        dlg = MonthPickDialog(self, s, (s.roster.info.year, s.roster.info.month))
        if not dlg.exec():
            return
        y, m = dlg.chosen()
        if not self.confirm_discard():
            return
        plan = s.plan_month(y, m)
        self._after_plan(plan)
        self.generate()

    def new_roster_new_file(self) -> None:
        """New Roster > Generate Using a New Excel File: pick, import, generate for the selected month."""
        if self.busy:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Choose employee workbook", str(Path.home()),
                                              "Excel workbook (*.xlsx)")
        if not path or not self.confirm_discard():
            return
        self.load_file(path, confirmed=True, then_generate=True)

    def regenerate(self) -> None:
        """Recalculate the current month. Approved manual changes that still follow the rules are kept; Undo restores."""
        s = self.session
        if self.busy or s.imported is None:
            return
        if s.has_unsaved_roster and s.roster is not None and not self.confirm(
                "Regenerate this month",
                f"Regenerate {s.roster.info.first:%B %Y} from the current employees and settings?\n\n"
                "Manual changes you approved are kept where they still follow the rules. "
                "Undo (Ctrl+Z on the Monthly Roster) brings the previous roster back.", "Regenerate"):
            return
        self.generate()

    def _after_plan(self, plan: dict) -> None:
        s = self.session
        self.p_settings.load_policy(s.policy)
        self._sync_month_controls()
        self.refresh_all()
        notes = [f"{plan['employees']} employees carried forward. {plan['continuity']}"]
        if plan["expired_leave_days_dropped"]:
            notes.append(f"{plan['expired_leave_days_dropped']} expired leave day(s) were not carried over.")
        if plan["ending"]:
            notes.append(f"{len(plan['ending'])} employee(s) have an end date before the month (they will show NA).")
        if plan["starting"]:
            notes.append(f"{len(plan['starting'])} employee(s) start during the month.")
        self.lbl_status.setText(f"Generating {s.year}-{s.month:02d}. " + " ".join(notes))

    # ============================================================ history
    def _fill_history_menu(self) -> None:
        s = self.session
        m = self.history_menu
        m.clear()
        items = s.store.list()
        cur = (s.roster.info.year, s.roster.info.month) if s.roster else None
        for meta in items:
            mark = "  (open)" if meta.key == cur else ""
            a = m.addAction(f"{meta.label}  |  {meta.employee_count} employees  |  {meta.status}{mark}")
            a.setToolTip(f"Generated {meta.generated_at[:16].replace('T', ' ')}, saved {meta.saved_at[:16].replace('T', ' ')}"
                         + (f", {meta.overrides} manual change(s)" if meta.overrides else ""))
            a.triggered.connect(lambda _c=False, y=meta.key[0], mo=meta.key[1]: self.open_history(y, mo))
        if s.store.problems:
            a = m.addAction(f"{len(s.store.problems)} saved file(s) could not be read: {', '.join(s.store.problems[:2])}")
            a.setEnabled(False)
        m.addSeparator()
        m.addAction("Open the saved-rosters folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(s.store.root))))

    def open_history(self, year: int, month: int) -> None:
        s = self.session
        if self.busy:
            return
        if s.roster is not None and (s.roster.info.year, s.roster.info.month) == (year, month) and s.save_state == "Saved":
            self.goto(PAGE_OVERVIEW)
            return
        if not self.confirm_discard():
            return
        try:
            rep = s.open_from_history(year, month)
        except SerializeError as exc:
            self.error("Saved roster", f"{exc}\n\nThe file was not changed.")
            return
        self.p_settings.load_policy(s.policy)
        self._sync_month_controls()
        self.goto(PAGE_OVERVIEW)
        self.refresh_all()
        extra = "" if rep.ok else f"  It has {len(rep.errors)} hard-rule finding(s) and cannot be exported until fixed."
        self.lbl_status.setText(f"Opened the saved roster for {s.roster.info.first:%B %Y}. Edits are kept only when you save.{extra}")

    def view_report(self) -> None:
        if self.session.roster is None:
            return
        if self.report_dialog is None:
            self.report_dialog = ReportDialog(self)
        self.report_dialog.open_report()

    def start_new_roster(self) -> None:
        """Back to the very first step (kept for completeness; the New Roster menu is the normal route)."""
        if self.busy or not self.confirm_discard():
            return
        self.session.start_new()
        self.lbl_status.setText("Ready - choose a workbook to start a new roster")
        self.refresh_all()
        self.goto(PAGE_OVERVIEW)

    # ============================================================ generate
    def primary_action(self) -> None:
        s = self.session
        if s.imported is None or not s.imported.can_schedule:
            self.choose_file()
        elif s.roster is None or s.is_stale:
            self.generate()
        else:
            self.export_roster()

    def generate(self) -> None:
        s = self.session
        if self.busy:
            return
        if s.imported is not None and s.imported.errors and s.imported.fixable:
            self._fix_imported()  # one click: repair what can be repaired, then carry on to generate
        if s.imported is None or not s.imported.can_schedule:
            self.error("Generate", "The workbook still has problems that cannot be fixed automatically, such as "
                                   "no employees or an unreadable header row. Open the validation report for details.")
            return
        if s.policy.weekend_policy is None:
            if not self._choose_weekend_policy():
                return
        problems = s.policy.problems()
        if problems:
            self.goto(PAGE_SETTINGS)
            self.error("Review policy before generating", "\n\n".join(problems))
            return
        self._failed = None
        w = GenerateWorker(s.build_request())  # the roster on screen is replaced only when the new one is valid
        self._start_job(w, self._generation_done, "Generating roster...")

    def _fix_imported(self) -> None:
        report = self.session.fix_import()
        self.lbl_status.setText(report.sentence())
        self.refresh_all()

    def _choose_weekend_policy(self) -> bool:
        """Ask for the (mandatory) weekend policy in place; returns True when a choice was applied."""
        dlg = WeekendPolicyDialog(self)
        if not dlg.exec():
            return False
        wp, fm, ack = dlg.choice()
        sp = self.p_settings
        sp.weekend.setCurrentIndex(sp.weekend.findData(wp))
        sp.friday.setCurrentIndex(sp.friday.findData(fm))
        sp.ack.setChecked(ack)
        self.session.set_policy(sp.collect())
        return True

    def _generation_done(self, res) -> None:
        s = self.session
        ap, self._autopilot = self._autopilot, None  # the autopilot continues only after a successful generation
        if not res.ok and s.roster is not None:
            self._failed = res  # keep the roster that is already on screen; explain why the new one was not produced
            self.refresh_all()
            self._show_failure(res, kept=True)
            return
        s.attach_result(res)
        self._failed = None
        self.refresh_all()
        if res.ok:
            self.goto(PAGE_OVERVIEW)  # the analytical summary first; the full roster is one click away
            if s.dropped_overrides:
                self.lbl_status.setText(f"{len(s.dropped_overrides)} manual change(s) no longer follow the rules and were "
                                        "not kept; the rest were preserved.")
            if ap is not None:
                self._autopilot_continue(ap)
            return
        self._show_failure(res, kept=False)

    def _show_failure(self, res, *, kept: bool) -> None:
        lines = []
        for d in res.diagnostics:
            lines.append(f"[{d.severity.value}] {d.message}" + (f"\n    -> {d.hint}" if d.hint else ""))
        if res.report and not res.report.ok:
            lines += [f"[ERROR] {i.message}" for i in res.report.errors[:5]]
        text = ("No new roster was produced. The roster on screen is unchanged.\n\n" if kept else "No roster was published.\n\n") \
            + "\n\n".join(lines[:8])
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("Roster could not be generated")
        box.setText(text)
        exp = box.addButton("Export diagnostic report...", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is exp:
            self.export_diagnostics()

    # ============================================================== export
    def _ask_save(self, title: str, default_name: str) -> tuple[str, bool] | None:
        folder = str((self.session.saved_path or self.session.path or Path.home() / "x").parent)
        path, _ = QFileDialog.getSaveFileName(self, title, str(Path(folder) / default_name), "Excel workbook (*.xlsx)")
        if not path:
            return None
        p = Path(path)
        changed = False
        if p.suffix.lower() != ".xlsx":
            p = p.with_name(p.name + ".xlsx")
            changed = True
        overwrite = p.exists()
        if overwrite and changed and not self.confirm("Overwrite file", f"{p.name} already exists. Replace it?", "Replace"):
            return None
        return str(p), overwrite

    def export_roster(self) -> None:
        s = self.session
        if self.busy:
            return
        if not s.can_export or s.roster is None or s.result is None or s.result.report is None:
            self.error("Download Excel", "There is no valid, up-to-date roster to export. Generate (or regenerate) first.")
            return
        if s.needs_soft_ack:
            rep = s.result.report
            if not self.confirm("Staffing targets not fully met",
                                f"{len(rep.soft_gaps)} soft target gap row(s) ({rep.total_soft_gap_units} head-count units) "
                                "remain. The workbook will list them under Validation & Exceptions.\n\nAcknowledge and export?",
                                "Acknowledge and export"):
                return
            s.soft_gap_ack = True
        chosen = self._ask_save("Save roster as Excel", default_filename(s.roster))
        if not chosen:
            return
        dest, overwrite = chosen
        w = ExportWorker(s.roster, s.result.report, dest, s.path, s.imported.sha256 if s.imported else "",
                         overwrite, s.soft_gap_ack, "")
        self._start_job(w, lambda out: self._export_done(out), "Writing Excel workbook...", cancellable=False)

    def export_monthly(self, kind: str) -> None:
        """Export menu: Monthly Roster | Monthly Analytical Report | Complete Roster and Report."""
        if kind == "roster":
            self.export_roster()
            return
        s = self.session
        if self.busy:
            return
        if s.roster is None or s.result is None or s.result.report is None or s.is_stale:
            self.error("Export", "There is no up-to-date roster to report on. Generate (or regenerate) first.")
            return
        if kind == "complete":
            if not s.can_export:
                self.error("Export", "The complete workbook contains the roster, which can only be exported when it passes "
                                     "validation. Fix the findings first, or export the analytical report alone.")
                return
            if s.needs_soft_ack:
                rep = s.result.report
                if not self.confirm("Staffing targets not fully met",
                                    f"{len(rep.soft_gaps)} soft target gap row(s) remain. They are listed in the workbook."
                                    "\n\nAcknowledge and export?", "Acknowledge and export"):
                    return
                s.soft_gap_ack = True
        chosen = self._ask_save(f"Save {EXPORT_KINDS[kind].lower()}", report_filename(s.roster, kind))
        if not chosen:
            return
        dest, overwrite = chosen
        w = CallWorker(export_monthly, kind, s.roster, s.result.report, dest, prev=s.previous_roster(),
                       source_path=s.path, source_sha256=s.imported.sha256 if s.imported else "",
                       allow_overwrite=overwrite, soft_gap_ack=s.soft_gap_ack)
        self._start_job(w, lambda out: self._export_done(out, kind), "Writing Excel workbook...", cancellable=False)

    def _export_done(self, out: Path, kind: str = "roster") -> None:
        s = self.session
        extra = ""
        if kind in ("roster", "complete"):
            s.mark_saved(out)
            try:  # an exported roster is also kept in Saved rosters (unless that would replace a different one)
                s.save_to_history()
                extra = "\n\nAlso added to Saved rosters."
            except HistoryConflict as c:
                extra = (f"\n\nNot added to Saved rosters: a different roster for {c.meta.label} is already saved "
                         "(Export > Save to saved rosters replaces it).")
            except (OSError, ValueError, SerializeError):
                extra = "\n\nThe copy in Saved rosters could not be written."
        self.refresh_all()
        self.lbl_status.setText(f"Saved {Path(out).name}")
        box = QMessageBox(self)
        box.setWindowTitle("Saved")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f"Saved and verified: {Path(out).name}\n\n{Path(out).parent}{extra}")
        open_btn = box.addButton("Open folder", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(out).parent)))

    # ============================================================ agents and assistant (3.3)
    def toggle_assistant(self) -> None:
        on = not self.assistant.isVisible()
        self.assistant.setVisible(on)
        if on:
            self.assistant.start()
            self.assistant.refresh()
            self.assistant.input.setFocus()

    def open_leave_desk(self, parse: agents.LeaveParse | None = None) -> None:
        """Agent 1: leave requests typed or pasted in plain words."""
        s = self.session
        if self.busy or s.roster is None:
            return
        text = "\n".join(dict.fromkeys(q.text for q in parse.requests)) if parse is not None else ""
        dlg = LeaveDeskDialog(self, s, text)
        if dlg.exec():
            self.apply_leave_parse(dlg.parse)

    def apply_leave_parse(self, parse: agents.LeaveParse) -> None:
        if self.busy or self.session.roster is None or not parse.requests:
            return
        w = CallWorker(agents.apply_leave_requests, self.session, parse)
        self._start_job(w, lambda res: self._leave_done(res, parse), "Applying leave...", cancellable=False)

    def _leave_done(self, res: agents.LeaveDeskResult, parse: agents.LeaveParse) -> None:
        self.refresh_all()
        skipped = f" {len(parse.issues)} line(s) could not be used." if parse.issues else ""
        if res.ok:
            extra = f" Recalculated team(s): {', '.join(res.teams)}." if res.teams else ""
            msg = f"Leave applied: {res.applied} person-day(s).{extra}{skipped} Ctrl+Z undoes it."
            self.lbl_status.setText(msg)
            if self.assistant.isVisible():
                self.assistant.say_bot(Reply(msg, [Action("Check the roster", "run_preflight")]))
        else:
            self.error("Leave not applied", "Nothing was changed:\n\n" + "\n".join(res.reasons))

    def run_preflight(self) -> None:
        """Agent 2: is the roster ready to send out, and what still needs a person?"""
        if self.busy or self.session.roster is None:
            return
        w = CallWorker(agents.preflight, self.session)
        self._start_job(w, self._preflight_done, "Checking the roster...", cancellable=False)

    def _preflight_done(self, pf: agents.Preflight) -> None:
        dlg = PreflightDialog(self, pf)
        dlg.exec()
        self._preflight_action(dlg.chosen)

    def _preflight_action(self, key: str) -> None:
        if key == "regenerate":
            self.regenerate()
        elif key == "smart_fix":
            self.goto(PAGE_OVERVIEW)
            tabs = self.p_overview.views
            for i in range(tabs.count()):
                if tabs.tabText(i) == "Smart Fix":
                    tabs.setCurrentIndex(i)
        elif key == "open_report":
            self.view_report()
        elif key == "save":
            self.save_history()
        elif key == "export":
            self.export_monthly("complete")

    def run_autopilot(self) -> None:
        """Agent 3: next month, generate, check, save and export in one go."""
        s = self.session
        if self.busy or s.roster is None or s.is_stale:
            return
        dlg = AutopilotDialog(self, s)
        if not dlg.exec():
            return
        if not self.confirm_discard():
            return
        self._autopilot = dlg.options()
        plan = s.next_month_plan()
        self._after_plan(plan)
        self.generate()
        if not self.busy:  # generation did not start (for example the policy dialog was cancelled)
            self._autopilot = None

    def _autopilot_continue(self, ap: dict) -> None:
        s = self.session
        pf = agents.preflight(s)
        if pf.verdict == "blocked":
            self.lbl_status.setText("Autopilot stopped: the new roster is blocked.")
            dlg = PreflightDialog(self, pf)
            dlg.exec()
            self._preflight_action(dlg.chosen)
            return
        notes = [f"Pre-flight: {pf.headline}"]
        if ap["save"]:
            try:
                meta = s.save_to_history()
                notes.append(f"Saved {meta.label} to Saved rosters.")
            except HistoryConflict as c:
                notes.append(f"Not saved: a different roster for {c.meta.label} is already in Saved rosters.")
            except (OSError, ValueError, SerializeError) as exc:
                notes.append(f"Could not save to Saved rosters: {exc}")
        if not ap["export"]:
            self._autopilot_summary(notes, None)
            return
        if s.needs_soft_ack:
            rep = s.result.report
            if not self.confirm("Staffing targets not fully met",
                                f"{len(rep.soft_gaps)} soft target gap row(s) remain. They are listed in the workbook."
                                "\n\nAcknowledge and export?", "Acknowledge and export"):
                notes.append("Not exported: staffing targets were not acknowledged.")
                self._autopilot_summary(notes, None)
                return
            s.soft_gap_ack = True
        folder = Path(ap["folder"])
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            notes.append(f"Not exported: the folder could not be created ({exc}).")
            self._autopilot_summary(notes, None)
            return
        dest = agents.unique_path(folder, report_filename(s.roster, "complete"))
        w = CallWorker(export_monthly, "complete", s.roster, s.result.report, dest, prev=s.previous_roster(),
                       source_path=s.path, source_sha256=s.imported.sha256 if s.imported else "",
                       allow_overwrite=False, soft_gap_ack=s.soft_gap_ack)
        self._start_job(w, lambda out: self._autopilot_exported(out, notes), "Writing Excel workbook...", cancellable=False)

    def _autopilot_exported(self, out: Path, notes: list[str]) -> None:
        s = self.session
        s.mark_saved(out)
        notes.append(f"Exported {Path(out).name}.")
        self.refresh_all()
        self._autopilot_summary(notes, Path(out))

    def _autopilot_summary(self, notes: list[str], out: Path | None) -> None:
        s = self.session
        label = f"{s.roster.info.first:%B %Y}" if s.roster else "next month"
        self.lbl_status.setText(f"Autopilot finished for {label}")
        if self.assistant.isVisible():
            self.assistant.say_bot(Reply(f"Autopilot finished for {label}.\n" + "\n".join(notes),
                                         [Action("Check the roster", "run_preflight")]))
        box = QMessageBox(self)
        box.setWindowTitle("Month autopilot")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(f"{label} is ready.\n\n" + "\n".join(notes))
        open_btn = box.addButton("Open folder", QMessageBox.ButtonRole.ActionRole) if out is not None else None
        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()
        if open_btn is not None and box.clickedButton() is open_btn and out is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(out.parent)))

    def _assistant_do(self, a: Action) -> None:
        """Run the action behind an assistant button. Only the person pressing the button starts a change."""
        k = a.key
        simple = {"choose_file": self.choose_file, "generate": self.generate, "goto_roster": lambda: self.goto(PAGE_ROSTER),
                  "goto_overview": lambda: self.goto(PAGE_OVERVIEW), "open_report": self.view_report,
                  "run_preflight": self.run_preflight, "run_autopilot": self.run_autopilot, "next_month": self.next_month,
                  "export_roster": lambda: self.export_monthly("roster"), "export_report": lambda: self.export_monthly("report"),
                  "export_complete": lambda: self.export_monthly("complete"), "save": self.save_history,
                  "regenerate": self.regenerate, "toggle_theme": self.toggle_theme,
                  "open_settings": lambda: self.goto(PAGE_SETTINGS),
                  "open_smartfix": lambda: self._preflight_action("smart_fix")}
        if k in simple:
            simple[k]()
        elif k == "open_leave_desk":
            self.open_leave_desk(a.payload if isinstance(a.payload, agents.LeaveParse) else None)
        elif k == "apply_leave" and isinstance(a.payload, agents.LeaveParse):
            self.apply_leave_parse(a.payload)
        elif k == "help":
            self.assistant.say_bot(Reply(HELP, self.assistant.bot.suggestions()))

    def export_diagnostics(self) -> None:
        s = self.session
        res = self._failed or s.result
        if res is None:
            return
        chosen = self._ask_save("Save diagnostic report", f"ShiftFlow_Diagnostics_{s.year}_{s.month:02d}.xlsx")
        if not chosen:
            return
        try:
            out = export_diagnostics(chosen[0], s.year, s.month, res.diagnostics, res.report,
                                     source_path=s.path, allow_overwrite=chosen[1])
            self.lbl_status.setText(f"Diagnostic report saved: {out.name} (not a roster)")
        except (ExportRefused, OSError) as exc:
            self.error("Diagnostic export", str(exc))

    def export_import_errors(self) -> None:
        s = self.session
        if not (s.imported and s.imported.issues):
            return
        chosen = self._ask_save("Save error workbook", "ShiftFlow_Import_Errors.xlsx")
        if not chosen:
            return
        try:
            out = export_import_errors(chosen[0], s.imported.issues, source_path=s.path, allow_overwrite=chosen[1])
            self.lbl_status.setText(f"Error workbook saved: {out.name}")
        except (ExportRefused, OSError) as exc:
            self.error("Error export", str(exc))


_ = (date, os)
