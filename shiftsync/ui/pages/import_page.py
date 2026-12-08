from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...excel.normalizer import FIELD_LABELS
from ..widgets.cards import Banner, DropZone

FIELDS = ["name", "team", "id", "location", "allowed", "fixed", "start", "end", "active", "leave", "phone"]


class ImportPage(QWidget):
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
        h = QLabel("Import Excel")
        h.setObjectName("h1")
        lay.addWidget(h)
        sub = QLabel("Select the workbook that lists your employees. It is opened read-only, checked for safety and "
                     "never changed or uploaded.")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        self.drop = DropZone()
        self.drop.file_dropped.connect(self.win.load_file)
        lay.addWidget(self.drop)
        row = QHBoxLayout()
        self.btn_choose = QPushButton("Choose workbook...")
        self.btn_choose.setObjectName("primary")
        self.btn_choose.clicked.connect(self.win.choose_file)
        self.btn_template = QPushButton("Download input template...")
        self.btn_template.clicked.connect(self.win.download_template)
        self.btn_adjust = QPushButton("Leave && fixed shifts...")
        self.btn_adjust.setToolTip("Team > employee > leave dates, fixed shift, start/end dates")
        self.btn_adjust.clicked.connect(self.win.open_adjustments)
        self.btn_mapping = QPushButton("Column mapping...")
        self.btn_mapping.setCheckable(True)
        self.btn_mapping.setToolTip("Only needed when the columns of your workbook were not recognised automatically")
        self.btn_mapping.toggled.connect(self._toggle_mapping)
        row.addWidget(self.btn_choose)
        row.addWidget(self.btn_template)
        row.addWidget(self.btn_adjust)
        row.addWidget(self.btn_mapping)
        row.addStretch(1)
        lay.addLayout(row)

        self.banner = Banner()
        lay.addWidget(self.banner)

        # counts
        self.counts = QLabel()
        self.counts.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.counts)

        # sheet preview
        gb = QGroupBox("Workbook sheets (preview)")
        gl = QVBoxLayout(gb)
        self.sheets = QListWidget()
        self.sheets.setMaximumHeight(150)
        self.sheets.itemChanged.connect(lambda *_: self._mark_dirty())
        self.sheets.currentRowChanged.connect(self._sheet_selected)
        gl.addWidget(self.sheets)
        self.preview = QTableWidget()
        self.preview.setMaximumHeight(190)
        self.preview.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        gl.addWidget(self.preview)
        lay.addWidget(gb)

        # mapping
        mg = QGroupBox("Column mapping (explicit - nothing is inferred silently)")
        ml = QFormLayout(mg)
        self.map_combos: dict[str, QComboBox] = {}
        for f in FIELDS:
            cb = QComboBox()
            cb.currentIndexChanged.connect(lambda *_: self._mark_dirty())
            cb.setAccessibleName(f"Column for {FIELD_LABELS[f]}")
            self.map_combos[f] = cb
            ml.addRow(FIELD_LABELS[f] + (" *" if f in ("name", "team") else ""), cb)
        self.header_row = QSpinBox()
        self.header_row.setRange(1, 200)
        self.header_row.valueChanged.connect(lambda *_: self._mark_dirty())
        ml.addRow("Header row", self.header_row)
        self.chk_team_sheet = QCheckBox("Infer team from the sheet name (no Team column)")
        self.chk_fill = QCheckBox("Blank Team cells repeat the team above (grouped layout)")
        self.chk_heading = QCheckBox("Rows with a single value are team headings for the rows below")
        for c in (self.chk_team_sheet, self.chk_fill, self.chk_heading):
            c.toggled.connect(lambda *_: self._mark_dirty())
            ml.addRow(c)
        self.default_loc = QLineEdit("Default")
        self.default_loc.setToolTip("Used when an employee has no Location")
        self.default_loc.textChanged.connect(lambda *_: self._mark_dirty())
        ml.addRow("Default location", self.default_loc)
        self.btn_apply = QPushButton("Apply mapping and re-import")
        self.btn_apply.clicked.connect(self.apply_mapping)
        self.btn_apply.setEnabled(False)
        ml.addRow(self.btn_apply)
        self.mapping_box = mg
        mg.setVisible(False)  # columns are detected automatically; shown on request or when import fails
        lay.addWidget(mg)

        # issues
        ig = QGroupBox("Validation results (row-level)")
        il = QVBoxLayout(ig)
        self.issues = QTableWidget(0, 5)
        self.issues.setHorizontalHeaderLabels(["Severity", "Sheet", "Row", "Column", "Message"])
        self.issues.horizontalHeader().setStretchLastSection(True)
        self.issues.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.issues.setMinimumHeight(180)
        il.addWidget(self.issues)
        self.btn_err = QPushButton("Export error workbook...")
        self.btn_err.clicked.connect(self.win.export_import_errors)
        il.addWidget(self.btn_err, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(ig)
        lay.addStretch(1)
        self._loading = False
        self.refresh()

    def _toggle_mapping(self, on: bool) -> None:
        self.mapping_box.setVisible(on)

    def _mark_dirty(self) -> None:
        if not self._loading:
            self.btn_apply.setEnabled(self.win.session.inspection is not None)

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        self._loading = True
        s = self.win.session
        imp, insp = s.imported, s.inspection
        self.btn_err.setEnabled(bool(imp and imp.issues))
        self.sheets.clear()
        self.issues.setRowCount(0)
        if insp is None or imp is None:
            self.counts.setText("<span style='color:gray'>No workbook loaded. Choose a workbook or download the template to start.</span>")
            self.banner.hide()
            self.btn_adjust.setEnabled(False)
            self.btn_mapping.setChecked(False)
            self.preview.clear()
            self.preview.setRowCount(0)
            self._loading = False
            return
        for sh in insp.sheets:
            it = QListWidgetItem(f"{sh.name}   [{sh.kind.replace('control:', 'control: ')}]  rows: {sh.data_rows}"
                                 + (f"  - {sh.notes[0]}" if sh.notes else ""))
            it.setData(Qt.ItemDataRole.UserRole, sh.name)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            selectable = not sh.kind.startswith("control") and sh.kind != "empty"
            if not selectable:
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if sh.name in (s.options.sheets if s.options else []) else Qt.CheckState.Unchecked)
            self.sheets.addItem(it)
        names = [self.sheets.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.sheets.count())]
        first = next((i for i, n in enumerate(names) if s.options and n in s.options.sheets), 0)
        self.sheets.setCurrentRow(first)
        self.chk_fill.setChecked(bool(s.options and s.options.fill_down_team))
        self.chk_heading.setChecked(bool(s.options and s.options.team_header_rows))
        self.default_loc.setText(s.options.default_location if s.options else "Default")
        self._fill_counts(imp)
        for i in imp.issues[:2000]:
            r = self.issues.rowCount()
            self.issues.insertRow(r)
            for c, v in enumerate((i.severity, i.sheet, str(i.row or ""), i.column, i.message)):
                self.issues.setItem(r, c, QTableWidgetItem(v))
        self.issues.resizeColumnsToContents()
        self.issues.horizontalHeader().setStretchLastSection(True)
        self.btn_adjust.setEnabled(bool(imp.employees))
        if imp.errors and not self.btn_mapping.isChecked():
            self.btn_mapping.setChecked(True)  # something was not understood: reveal the mapping to fix it
        if imp.errors:
            self.banner.show_message("error", f"{len(imp.errors)} error(s): scheduling is blocked until they are fixed. "
                                              "Correct the workbook or the mapping, or export the error workbook.")
        elif imp.warnings:
            self.banner.show_message("warn", f"Imported {len(imp.employees)} employees with {len(imp.warnings)} warning(s).")
        else:
            self.banner.show_message("ok", f"Imported {len(imp.employees)} employees with no issues.")
        self._loading = False
        self.btn_apply.setEnabled(False)

    def _fill_counts(self, imp) -> None:
        pol = ("Policy sheet found" if imp.policy_found else "no Policy sheet")
        cov = f"{len(imp.coverage.rules)} coverage rule(s)" if imp.coverage.rules else "no coverage targets (balanced default)"
        hist = f"history for {len(imp.history)} employee(s)" if len(imp.history) else "no rotation history"
        self.counts.setText(
            f"<b>{len(imp.employees)}</b> employees &nbsp;|&nbsp; <b>{len(imp.teams)}</b> teams &nbsp;|&nbsp; "
            f"<b>{len(imp.locations)}</b> locations &nbsp;|&nbsp; {imp.rows_read} rows read &nbsp;|&nbsp; "
            f"<b style='color:#c0392b'>{len(imp.errors)} errors</b> &nbsp;|&nbsp; {len(imp.warnings)} warnings "
            f"<br><span style='color:gray'>{cov}; {hist}; {pol}; layout: {imp.layout}"
            + (f"; {imp.id_generated} generated IDs" if imp.id_generated else "") + "</span>")

    def _current_sheet(self) -> str | None:
        it = self.sheets.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _sheet_selected(self, _row: int) -> None:
        s = self.win.session
        name = self._current_sheet()
        if not name or not s.inspection:
            return
        sh = s.inspection.sheet(name)
        self._loading = True
        for f, cb in self.map_combos.items():
            cb.clear()
            cb.addItem("(not mapped)", None)
            for i, hname in enumerate(sh.headers):
                cb.addItem(f"{_col_letter(i)}: {hname}", i)
            cur = (s.options.mappings.get(name, sh.mapping) if s.options else sh.mapping).get(f)
            cb.setCurrentIndex(0 if cur is None else cur + 1)
        self.header_row.setValue((s.options.header_rows.get(name) if s.options else None) or sh.header_row or 1)
        self.chk_team_sheet.setChecked(bool(s.options.team_from_sheet_name.get(name) if s.options else sh.team_from_sheet_name))
        self.preview.clear()
        self.preview.setColumnCount(len(sh.headers))
        self.preview.setHorizontalHeaderLabels(sh.headers)
        self.preview.setRowCount(len(sh.sample))
        for r, row in enumerate(sh.sample):
            for c, v in enumerate(row[:len(sh.headers)]):
                self.preview.setItem(r, c, QTableWidgetItem(v))
        self.preview.resizeColumnsToContents()
        self._loading = False

    def apply_mapping(self) -> None:
        s = self.win.session
        if not s.inspection or not s.options:
            return
        name = self._current_sheet()
        opts = s.options
        opts.sheets = [self.sheets.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.sheets.count())
                       if self.sheets.item(i).checkState() == Qt.CheckState.Checked]
        if name:
            opts.mappings[name] = {f: cb.currentData() for f, cb in self.map_combos.items()}
            opts.header_rows[name] = self.header_row.value()
            opts.team_from_sheet_name[name] = self.chk_team_sheet.isChecked()
        opts.fill_down_team = self.chk_fill.isChecked()
        opts.team_header_rows = self.chk_heading.isChecked()
        opts.default_location = self.default_loc.text().strip() or "Default"
        self.win.reimport(opts)


def _col_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s
