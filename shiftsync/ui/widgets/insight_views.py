"""Overview building blocks: drill-down dialog, coverage heatmap, Smart Fix list and workload/fairness table."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...scheduling.validator import validate_roster
from ...services import insights
from ...ui import theme
from ..workers.workers import CallWorker
from .cards import Banner

HEAT_LIGHT = {insights.GREEN: ("#DDEFDF", "#1C5A33"), insights.YELLOW: ("#FBEFC9", "#6A4A00"),
              insights.RED: ("#F6D9D1", "#7A2414"), insights.BLUE: ("#D4E8F3", "#134563"),
              insights.GREY: ("#E6EBE4", "#5E6E63")}
HEAT_DARK = {insights.GREEN: ("#1E5536", "#DDF7E6"), insights.YELLOW: ("#6E5212", "#FFEDC0"),
             insights.RED: ("#6E2A1E", "#FFDAD2"), insights.BLUE: ("#1E4A63", "#DDEEF8"),
             insights.GREY: ("#22322A", "#A9BBAE")}
STATUS_WORD = {insights.GREEN: "OK", insights.YELLOW: "Minor shortage", insights.RED: "Critical shortage",
               insights.BLUE: "Excess", insights.GREY: "Not applicable"}


def heat_colors() -> dict[str, tuple[str, str]]:
    return HEAT_DARK if theme.tokens().name == "dark" else HEAT_LIGHT


class DrillDialog(QDialog):
    """Searchable table behind a KPI or the validation report. Filtering hides rows; nothing is dropped."""

    def __init__(self, parent, title: str, headers, rows, note: str = ""):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(900, 520)
        lay = QVBoxLayout(self)
        if note:
            n = QLabel(note)
            n.setWordWrap(True)
            n.setObjectName("muted")
            lay.addWidget(n)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search...")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search this list")
        lay.addWidget(self.search)
        self.table = QTableWidget(len(rows), len(headers))
        self.table.setHorizontalHeaderLabels(list(headers))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                self.table.setItem(i, j, QTableWidgetItem(str(v)))
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setStretchLastSection(True)
        lay.addWidget(self.table, 1)
        self.count = QLabel()
        lay.addWidget(self.count)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        bb.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        lay.addWidget(bb)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)  # debounce typing
        self._timer.timeout.connect(self._filter)
        self.search.textChanged.connect(lambda _t: self._timer.start())
        self._filter()

    def _filter(self) -> None:
        q = self.search.text().strip().casefold()
        shown = 0
        for i in range(self.table.rowCount()):
            hit = not q or any(q in (self.table.item(i, j).text().casefold()) for j in range(self.table.columnCount()))
            self.table.setRowHidden(i, not hit)
            shown += hit
        self.count.setText(f"{shown} of {self.table.rowCount()} row(s)")


# --------------------------------------------------------------------------- heatmap
class HeatmapView(QWidget):
    """Coverage heatmap: pool x shift against week or date. Every cell says its numbers in text, not just colour."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cells: dict[tuple[int, int], insights.HeatCell] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        bar = QHBoxLayout()
        self.level = QComboBox()
        self.level.addItem("By week", "week")
        self.level.addItem("By date", "date")
        self.team = QComboBox()
        self.shift = QComboBox()
        self.shift.addItem("All shifts", "")
        for s in ("S1", "S2", "S3"):
            self.shift.addItem(s, s)
        self.minor = QSpinBox()
        self.minor.setRange(0, 20)
        self.minor.setValue(1)
        self.minor.setToolTip("A shortage up to this many people is shown yellow (warning); more is red (critical)")
        self.excess = QSpinBox()
        self.excess.setRange(0, 20)
        self.excess.setToolTip("Staffed above the requirement by more than this many people shows blue (excess)")
        for w, n in ((self.level, "Heatmap level"), (self.team, "Heatmap team"), (self.shift, "Heatmap shift"),
                     (self.minor, "Minor shortage threshold"), (self.excess, "Excess margin")):
            w.setAccessibleName(n)
        bar.addWidget(self.level)
        bar.addWidget(self.team)
        bar.addWidget(self.shift)
        bar.addWidget(QLabel("Yellow up to"))
        bar.addWidget(self.minor)
        bar.addWidget(QLabel("Blue above +"))
        bar.addWidget(self.excess)
        bar.addStretch(1)
        self.legend = QLabel()
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        bar.addWidget(self.legend)
        lay.addLayout(bar)
        self.table = QTableWidget()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setAccessibleName("Coverage heatmap")
        lay.addWidget(self.table, 1)
        self.detail = QLabel("Click a cell to see the requirement, the people available and what could fix it.")
        self.detail.setWordWrap(True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        box = QFrame()
        box.setObjectName("card")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(10, 6, 10, 6)
        bl.addWidget(self.detail)
        box.setMaximumHeight(150)
        lay.addWidget(box)
        for w in (self.level, self.team, self.shift):
            w.currentIndexChanged.connect(self.refresh)
        for w in (self.minor, self.excess):
            w.valueChanged.connect(self.refresh)
        self.table.currentCellChanged.connect(self._clicked)
        self._loading = False

    def refresh(self, *_a) -> None:
        if self._loading:
            return
        r = self.win.session.roster
        self._loading = True
        cur = self.team.currentData()
        self.team.clear()
        self.team.addItem("All teams", "")
        for n in sorted({e.team for e in r.employees}, key=str.casefold) if r else []:
            self.team.addItem(n, n)
        i = self.team.findData(cur)
        self.team.setCurrentIndex(max(i, 0))
        self._loading = False
        t = self.table
        t.clear()
        self.cells.clear()
        if r is None:
            t.setRowCount(0)
            t.setColumnCount(0)
            self.legend.setText("")
            self.detail.setText("Generate a roster to see coverage.")
            return
        th = insights.HeatThresholds(self.minor.value(), self.excess.value())
        cells = insights.heatmap(r, self.level.currentData(), team=self.team.currentData() or None,
                                 shift=self.shift.currentData() or None, thresholds=th)
        cols = sorted({c.when for c in cells})
        rows = sorted({(c.group, c.shift) for c in cells}, key=lambda k: (k[0].casefold(), k[1]))
        ci, ri = {d: i for i, d in enumerate(cols)}, {k: i for i, k in enumerate(rows)}
        t.setRowCount(len(rows))
        t.setColumnCount(len(cols))
        wk = self.level.currentData() == "week"
        t.setHorizontalHeaderLabels([f"{d:%d %b}" if wk else f"{d:%d}\n{d:%a}" for d in cols])
        t.setVerticalHeaderLabels([f"{g}  ·  {s}" for g, s in rows])
        pal = heat_colors()
        for c in cells:
            it = QTableWidgetItem(c.text)
            it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            bg, fg = pal[c.status]
            it.setBackground(QBrush(QColor(bg)))
            it.setForeground(QBrush(QColor(fg)))
            it.setToolTip(f"{c.group} {c.shift}: {STATUS_WORD[c.status]}")
            row, col = ri[(c.group, c.shift)], ci[c.when]
            t.setItem(row, col, it)
            self.cells[(row, col)] = c
        if wk:  # few columns: use the whole width instead of leaving an empty band
            t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        else:
            t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
            for j in range(len(cols)):
                t.setColumnWidth(j, 40)
        t.verticalHeader().setMinimumWidth(150)
        self.legend.setText(" ".join(
            f"<span style='background:{pal[k][0]};color:{pal[k][1]};padding:1px 6px'>{STATUS_WORD[k]}</span>"
            for k in (insights.GREEN, insights.YELLOW, insights.RED, insights.BLUE, insights.GREY)))
        self.detail.setText(f"{len(cells)} cell(s). Click a cell for details." if cells else "No coverage data for this selection.")

    def _clicked(self, row: int, col: int, *_a) -> None:
        c = self.cells.get((row, col))
        r = self.win.session.roster
        if c is None or r is None:
            return
        when = f"week of {c.when:%a %d %b %Y}" if self.level.currentData() == "week" else f"{c.when:%a %d %b %Y}"
        head = (f"<b>{c.team}</b> &middot; location: {c.location if c.location != '*' else 'all locations of the team'}"
                f" &middot; {when} &middot; shift <b>{c.shift}</b> &middot; <b>{STATUS_WORD[c.status]}</b>")
        if c.required is None:
            self.detail.setText(head + "<br>Coverage cannot be evaluated: no staffing requirement is defined for this "
                                       "pool and date (and weekends have none), so none is assumed.")
            return
        mon = c.when - timedelta(days=c.when.weekday())
        by_loc: dict[str, int] = defaultdict(int)
        for e in insights._members(r, c):
            if r.code(e.employee_id, c.when) == c.shift:
                by_loc[e.location or "(none)"] += 1
        elig = insights.eligible_replacements(r, c)
        lines = [head, f"Required <b>{c.required}</b> &middot; assigned <b>{c.assigned}</b> &middot; difference "
                       f"<b>{c.difference:+d}</b> &middot; assigned by location: "
                       + (", ".join(f"{k} {v}" for k, v in sorted(by_loc.items())) or "none")]
        if c.difference is not None and c.difference < 0:
            names = ", ".join(e.name for e in elig[:8]) + (f" (+{len(elig) - 8} more)" if len(elig) > 8 else "")
            lines.append(f"Eligible people not on this shift that week: {len(elig)}" + (f" ({names})" if elig else ""))
            recs = insights.smart_fix(r, only=(c.group, mon, c.shift), baseline=self.win.session.result.report)
            if recs:
                lines.append("<b>Recommended</b>: " + "; ".join(
                    f"move {x.name} {x.from_shift}→{x.to_shift} (week of {x.monday:%d %b}, "
                    f"{x.gap_before - x.gap_after} shortage unit(s) fixed)" for x in recs[:3])
                    + ". Open <b>Smart Fix</b> to preview and apply.")
            else:
                lines.append("<b>Recommended</b>: no verified fix. Everyone who could move is needed on their own shift, or "
                             "the move would break a hard rule (rest, rotation, weekly hours). Consider leave rescheduling "
                             "or adding capacity.")
        elif c.difference is not None and c.difference > 0:
            lines.append("Excess: these people could cover another shift that is short (see Smart Fix).")
        else:
            lines.append("Requirement met: no action needed.")
        self.detail.setText("<br>".join(lines))


# ------------------------------------------------------------------------- Smart Fix
class SmartFixView(QWidget):
    """Verified, ranked recommendations with preview; apply the ticked ones (or the selected rows), or all compatible."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.recs: list[insights.Recommendation] = []
        self._token = None
        self._notice: tuple[str, str] | None = None  # (banner kind, text) of the last apply, kept across recalculations
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        self.banner = Banner()
        lay.addWidget(self.banner)
        self.info = QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Apply", "Team / pool", "Week of", "Person", "Change", "Shortage after",
                                              "Why this one"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)  # smooth sideways scrolling
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        hh = self.table.horizontalHeader()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)  # every column keeps its full text: scroll, don't cut
        self.table.setAccessibleName("Smart Fix recommendations")
        self.table.itemChanged.connect(self._update_buttons)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.btn_sel = QPushButton("Apply ticked")
        self.btn_all = QPushButton("Apply all compatible")
        self.btn_sel.setObjectName("success")
        self.btn_all.setObjectName("primary")
        self.btn_sel.setToolTip("Tick the boxes (or select rows) and apply them. Each change is validated again against all "
                                "hard rules before it is kept")
        self.btn_all.setToolTip("Applies the list from the top; any item that no longer helps or would break a rule is skipped")
        self.btn_sel.clicked.connect(self._apply_ticked)
        self.btn_all.clicked.connect(self._apply_all)
        row.addWidget(self.btn_sel)
        row.addWidget(self.btn_all)
        row.addStretch(1)
        lay.addLayout(row)

    # ----------------------------------------------------------------- state
    def refresh(self) -> None:
        s = self.win.session
        r = s.roster
        self.btn_sel.setEnabled(False)
        self.btn_all.setEnabled(False)
        if r is None:
            self.table.setRowCount(0)
            self.recs = []
            self.banner.hide()
            self.info.setText("Generate a roster to get recommendations.")
            return
        if "fix" in s._cache and self._token is r:
            self._fill(s._cache["fix"])
            return
        if self._token is r or self.win.busy:
            return  # already computing (or tried) for this exact roster; a change creates a new roster object
        self._token = r
        self.info.setText("Checking every shortage against all hard rules...")
        rep = s.result.report if s.result else None
        self.win.start_background(CallWorker(insights.smart_fix, r, baseline=rep), lambda recs: self._loaded(r, recs),
                                  "Analysing staffing shortages...")

    def _loaded(self, roster, recs) -> None:
        s = self.win.session
        if s.roster is not roster:
            return  # the roster changed while we were computing: discard the stale answer
        s._cache["fix"] = recs
        self._token = roster
        self._fill(recs)
        if self._notice:  # the "Ready" status of the finished calculation must not hide what Apply just did
            self.win.lbl_status.setText(self._notice[1])

    def _fill(self, recs) -> None:
        self.recs = list(recs)
        t = self.table
        t.blockSignals(True)
        t.setRowCount(len(recs))
        for i, x in enumerate(recs):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Unchecked)
            t.setItem(i, 0, chk)
            for j, v in enumerate((x.group, f"{x.monday:%d %b}", f"{x.name} ({x.employee_id})",
                                   f"{x.from_shift} → {x.to_shift}", f"{x.gap_after} (was {x.gap_before})",
                                   x.explanation), start=1):
                t.setItem(i, j, QTableWidgetItem(str(v)))
        t.blockSignals(False)
        t.resizeColumnsToContents()
        rep = self.win.session.result.report if self.win.session.result else None
        units = rep.total_soft_gap_units if rep else 0
        r = self.win.session.roster
        structural = 0
        if r is not None and units:
            from ...services import analytics
            structural = len({(x.group, x.on_date) for x in analytics.coverage_rows(r)
                              if x.on_date.weekday() < 5 and all(t is not None for t in x.target)
                              and sum(t for t in x.target if t is not None) > x.available})
        why = (f" {structural} pool-day(s) are structural: the pool has fewer available people than the total of its targets, "
               "so only adding people or lowering a target can close them." if structural else "")
        self.info.setText(
            f"{len(recs)} verified recommendation(s) for {units} shortage unit(s). Each was checked by the independent "
            "validator: no hard rule is broken and the total shortage goes down. Tick the boxes (or select rows), "
            "then Apply ticked." + why if recs else
            ("No staffing shortages: nothing to fix." if not units else
             f"{units} shortage unit(s) remain but no safe move exists: every eligible person is needed on their own shift "
             "or moving them would break a hard rule." + why))
        if self._notice:
            self.banner.show_message(*self._notice)
        else:
            self.banner.hide()
        self._update_buttons()

    def _picked_rows(self) -> list[int]:
        t = self.table
        ticked = [i for i in range(t.rowCount()) if t.item(i, 0) and t.item(i, 0).checkState() == Qt.CheckState.Checked]
        if ticked:
            return ticked
        return sorted({ix.row() for ix in t.selectionModel().selectedRows()}) if t.selectionModel() else []

    def _update_buttons(self) -> None:
        busy = self.win.busy
        n = len(self._picked_rows())
        self.btn_sel.setText(f"Apply ticked ({n})" if n else "Apply ticked")
        self.btn_sel.setEnabled(bool(self.recs) and not busy)
        self.btn_all.setText(f"Apply all compatible ({len(self.recs)})" if self.recs else "Apply all compatible")
        self.btn_all.setEnabled(bool(self.recs) and not busy)

    # ----------------------------------------------------------------- apply
    def _apply_ticked(self) -> None:
        rows = self._picked_rows()
        if not rows:
            QMessageBox.information(self, "Smart Fix", "Tick the box at the start of a row (or select a row) first, "
                                                       "then press Apply ticked. Or use Apply all compatible.")
            return
        self._apply([self.recs[i] for i in rows])

    def _apply_all(self) -> None:
        self._apply(list(self.recs))

    def _apply(self, picked: list) -> None:
        s = self.win.session
        r = s.roster
        if r is None or not picked or self.win.busy:
            return
        before = s.result.report.total_soft_gap_units if s.result and s.result.report else 0

        def job():
            new, applied, skipped = insights.apply_recommendations(r, picked)
            return new, applied, skipped, (validate_roster(new) if applied else None)

        self.btn_sel.setEnabled(False)
        self.btn_all.setEnabled(False)
        self.win.start_background(CallWorker(job), lambda out: self._applied(r, before, out),
                                  f"Applying {len(picked)} Smart Fix change(s)...")

    def _applied(self, roster, before: int, out) -> None:
        new, applied, skipped, rep = out
        s = self.win.session
        if s.roster is not roster:
            self._notice = ("warn", "The roster changed while the fixes were being checked, so nothing was applied. "
                                    "Review the new list and apply again.")
        elif applied and rep is not None:
            s.replace_roster(new, rep)
            after = rep.total_soft_gap_units
            self._notice = ("ok", f"Applied {len(applied)} change(s): shortage {before} → {after}."
                                  + (f" Skipped {len(skipped)} that no longer helped." if skipped else "")
                                  + " Undo is on the Monthly Roster (Ctrl+Z).")
        else:
            self._notice = ("warn", f"Nothing was applied: all {len(skipped)} selected change(s) no longer help or would "
                                    "break a hard rule on the current roster.")
        self.win.lbl_status.setText(self._notice[1])
        self.win.refresh_all()


# ----------------------------------------------------------------------- fairness
class FairnessView(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 0)
        self.note = QLabel("People are compared only with eligible peers in their own pool. A fixed shift, shift "
                           "restriction, leave or part-month dates explains a difference and is not flagged. Night weeks "
                           "include last month's rotation history.")
        self.note.setWordWrap(True)
        self.note.setObjectName("muted")
        lay.addWidget(self.note)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Team / pool", "People", "Hours (min – max)", "Night weeks (min – max)",
                                              "Longest run (days)", "Outside the usual range", "Notes"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        hh.setStretchLastSection(False)
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        lay.addWidget(self.table, 1)

    def refresh(self) -> None:
        r = self.win.session.roster
        rows = insights.fairness(r) if r else []
        t = self.table
        t.setRowCount(len(rows))
        for i, f in enumerate(rows):
            vals = (f.group, f.people, f"{f.hours_min:g} – {f.hours_max:g}", f"{f.night_min} – {f.night_max}",
                    f.max_consecutive_days, "; ".join(f.outliers) or "none", f.note)
            for j, v in enumerate(vals):
                t.setItem(i, j, QTableWidgetItem(str(v)))


_ = (QCheckBox, Slot, date)
