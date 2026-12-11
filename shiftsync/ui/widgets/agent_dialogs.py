"""Dialogs of the three task agents: Leave desk, Pre-flight check and Month autopilot (3.3). Logic is in services/agents.py."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...services import agents, insights
from .. import theme
from .cards import Banner

EXAMPLE = ("Ravi S 8-9 Dec\n"
           "EMP003, EMP004 15 Dec to 17 Dec\n"
           "8-9 Dec: Priya P and Meera A\n"
           "cancel leave EMP003 16 Dec")


class LeaveDeskDialog(QDialog):
    """Paste leave requests in plain words; see what was understood, what was not, and the coverage impact; apply as one step."""

    def __init__(self, parent, session, text: str = "") -> None:
        super().__init__(parent)
        self.session = session
        self.parse = agents.LeaveParse(0, 0)
        self.setWindowTitle("Leave desk")
        self.resize(820, 600)
        lay = QVBoxLayout(self)
        intro = QLabel("Paste or type leave requests, one per line. Use names or employee IDs and any common date style. "
                       "Weekends and dates outside the month are skipped and listed. Nothing changes until you press Apply.")
        intro.setWordWrap(True)
        intro.setObjectName("muted")
        lay.addWidget(intro)
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText(EXAMPLE)
        self.edit.setAccessibleName("Leave requests")
        self.edit.setMaximumHeight(130)
        self.edit.setPlainText(text)
        lay.addWidget(self.edit)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Line", "People", "Days", "Type", "Notes"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setAccessibleName("Understood requests")
        lay.addWidget(self.table, 1)
        self.issues = QLabel()
        self.issues.setWordWrap(True)
        self.issues.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.issues)
        self.impact = QLabel("")
        self.impact.setWordWrap(True)
        self.impact.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.impact)
        row = QHBoxLayout()
        self.btn_example = QPushButton("Insert example")
        self.btn_example.setToolTip("Fill the box with sample lines to see the formats that are understood")
        self.btn_preview = QPushButton("Preview impact")
        self.btn_preview.setObjectName("info")
        self.btn_preview.setToolTip("Show new shortages and possible replacements before applying")
        self.btn_apply = QPushButton("Apply")
        self.btn_apply.setObjectName("success")
        cancel = QPushButton("Cancel")
        row.addWidget(self.btn_example)
        row.addStretch(1)
        row.addWidget(self.btn_preview)
        row.addWidget(cancel)
        row.addWidget(self.btn_apply)
        lay.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(350)  # read again once typing pauses
        self.edit.textChanged.connect(self._timer.start)
        self._timer.timeout.connect(self.read)
        self.btn_example.clicked.connect(lambda: self.edit.setPlainText(EXAMPLE))
        self.btn_preview.clicked.connect(self.preview)
        self.btn_apply.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        self.read()

    def read(self) -> None:
        r = self.session.roster
        p = agents.parse_leave_requests(self.edit.toPlainText(), r.employees, r.info.year, r.info.month)
        self.parse = p
        self.table.setRowCount(len(p.requests))
        for i, q in enumerate(p.requests):
            who = ", ".join(n for _id, n in q.employees)
            days = (f"{q.dates[0]:%d %b}" if len(q.dates) == 1
                    else f"{q.dates[0]:%d %b} to {q.dates[-1]:%d %b} ({len(q.dates)})")
            vals = (str(q.line_no), who, days, "Remove leave" if q.mode == "remove" else "Add leave", "; ".join(q.notes))
            for c, v in enumerate(vals):
                self.table.setItem(i, c, QTableWidgetItem(v))
        self.table.resizeColumnToContents(0)
        self.table.setColumnWidth(1, 250)
        self.table.setColumnWidth(2, 190)
        rs = theme.roles()["danger"]
        self.issues.setText("".join(
            f"<div style='color:{rs.soft_text}'><b>Line {i.line_no}</b> could not be used: {i.problem.rstrip('.')}. <i>{i.suggestion}</i></div>"
            for i in p.issues))
        self.impact.setText("")
        n = len(p.requests)
        self.btn_apply.setEnabled(n > 0)
        self.btn_preview.setEnabled(any(q.mode == "add" for q in p.requests))
        self.btn_apply.setText(f"Apply {p.day_count} leave day(s)" if n else "Apply")

    def preview(self) -> None:
        add = [q for q in self.parse.requests if q.mode == "add"]
        ids = sorted({e for q in add for e, _n in q.employees})
        days = sorted({d for q in add for d in q.dates})
        imp = insights.leave_impact(self.session.roster, ids, days)
        if imp.errors:
            self.impact.setText("<b>Edited in place this would break a hard rule</b>: " + "; ".join(imp.errors[:2])
                                + "<br>Applying recalculates only the affected team(s) instead.")
            return
        lines = [f"<b>{len(imp.new_shortages)}</b> new shortage(s) if applied."]
        for g, d, sh, gap in imp.new_shortages[:5]:
            lines.append(f"&bull; {g} {d:%a %d %b} {sh}: short by {gap}")
        if imp.replacements:
            lines.append("<b>Possible cover</b>: " + "; ".join(
                f"{x.name} {x.from_shift} to {x.to_shift} (week of {x.monday:%d %b})" for x in imp.replacements[:3]))
        self.impact.setText("<br>".join(lines))


class PreflightDialog(QDialog):
    """The pre-flight verdict with one button per item that needs a person. ``chosen`` holds the pressed action key."""

    def __init__(self, parent, result: agents.Preflight) -> None:
        super().__init__(parent)
        self.chosen = ""
        self.setWindowTitle("Pre-flight check")
        self.resize(640, 520)
        lay = QVBoxLayout(self)
        banner = Banner()
        banner.show_message({"ready": "ok", "attention": "warn", "blocked": "error"}[result.verdict], result.headline)
        lay.addWidget(banner)
        rs = theme.roles()
        tone = {"blocker": "danger", "attention": "warn", "info": "info", "ok": "success"}
        label = {"blocker": "Blocks export", "attention": "Look at", "info": "Note", "ok": "Fine"}
        order = {"blocker": 0, "attention": 1, "info": 2, "ok": 3}
        for c in sorted(result.checks, key=lambda c: order[c.level]):
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 2, 0, 2)
            chip = QLabel(label[c.level])
            chip.setFixedWidth(92)
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            r = rs[tone[c.level]]
            chip.setStyleSheet(f"background:{r.soft}; color:{r.soft_text}; border:1px solid {r.soft_border};"
                               "border-radius:9px; padding:2px 6px; font-weight:650;")
            text = QLabel(f"<b>{c.title}</b><br><span style='color:{theme.tokens().muted}'>{c.detail}</span>")
            text.setWordWrap(True)
            text.setTextFormat(Qt.TextFormat.RichText)
            h.addWidget(chip)
            h.addWidget(text, 1)
            if c.action:
                b = QPushButton(c.action_label or "Open")
                b.setObjectName("secondary")
                b.clicked.connect(lambda _=False, a=c.action: self._pick(a))
                h.addWidget(b)
            lay.addWidget(row)
        lay.addStretch(1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        if result.verdict != "blocked":
            ex = QPushButton("Export complete workbook")
            ex.setObjectName("success")
            ex.clicked.connect(lambda: self._pick("export"))
            foot.addWidget(ex)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        foot.addWidget(close)
        lay.addLayout(foot)

    def _pick(self, action: str) -> None:
        self.chosen = action
        self.accept()


class AutopilotDialog(QDialog):
    """Explains what the autopilot will do, asks for the export folder, and nothing else."""

    def __init__(self, parent, session) -> None:
        super().__init__(parent)
        self.setWindowTitle("Month autopilot")
        self.resize(640, 360)
        lay = QVBoxLayout(self)
        steps = agents.autopilot_steps(session)
        head = QLabel("<b>The autopilot prepares the next month in one go.</b> It uses the same rules and validator as a "
                      "manual run, and stops with an explanation if the roster cannot pass them.")
        head.setWordWrap(True)
        lay.addWidget(head)
        for i, st in enumerate(steps, start=1):  # a real sequence: numbering is meaningful here
            lab = QLabel(f"{i}. {st}")
            lab.setWordWrap(True)
            lay.addWidget(lab)
        self.cb_save = QCheckBox("Save to Saved rosters")
        self.cb_save.setChecked(True)
        self.cb_export = QCheckBox("Export the complete workbook")
        self.cb_export.setChecked(True)
        lay.addWidget(self.cb_save)
        lay.addWidget(self.cb_export)
        row = QHBoxLayout()
        self.folder = QLineEdit(str(Path.home()))
        self.folder.setAccessibleName("Export folder")
        browse = QPushButton("Choose folder...")
        browse.clicked.connect(self._browse)
        row.addWidget(QLabel("Export folder"))
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        lay.addLayout(row)
        self.cb_export.toggled.connect(self.folder.setEnabled)
        self.cb_export.toggled.connect(browse.setEnabled)
        lay.addStretch(1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        go = QPushButton("Start autopilot")
        go.setObjectName("primary")
        cancel = QPushButton("Cancel")
        go.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        foot.addWidget(cancel)
        foot.addWidget(go)
        lay.addLayout(foot)

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Export folder", self.folder.text())
        if d:
            self.folder.setText(d)

    def options(self) -> dict:
        return {"save": self.cb_save.isChecked(), "export": self.cb_export.isChecked(), "folder": Path(self.folder.text())}
