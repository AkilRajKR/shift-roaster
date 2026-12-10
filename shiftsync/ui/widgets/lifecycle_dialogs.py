"""Small dialogs for the roster lifecycle."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QSpinBox,
    QVBoxLayout,
)

from ...scheduling.calendar_utils import MAX_YEAR, MIN_YEAR

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December"]


class MonthPickDialog(QDialog):
    """Pick the month to generate next. Shows, before anything happens, where the rotation will continue from."""

    def __init__(self, parent, session, current: tuple[int, int]):
        super().__init__(parent)
        self.session, self.current = session, current
        self.setWindowTitle("Generate for a different month")
        v = QVBoxLayout(self)
        v.addWidget(QLabel("Employees, restrictions and rotation history are carried over. Leave that has already "
                           "passed is not."))
        form = QFormLayout()
        self.cb_month = QComboBox()
        self.cb_month.addItems(MONTHS)
        self.cb_month.setAccessibleName("Month")
        self.sp_year = QSpinBox()
        self.sp_year.setRange(MIN_YEAR, MAX_YEAR)
        self.sp_year.setAccessibleName("Year")
        y, m = current
        m += 1
        if m > 12:
            y, m = y + 1, 1
        self.cb_month.setCurrentIndex(m - 1)
        self.sp_year.setValue(y)
        form.addRow("Month", self.cb_month)
        form.addRow("Year", self.sp_year)
        v.addLayout(form)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setObjectName("muted")
        v.addWidget(self.hint)
        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.bb.button(QDialogButtonBox.StandardButton.Ok).setText("Generate")
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        v.addWidget(self.bb)
        self.cb_month.currentIndexChanged.connect(self._update)
        self.sp_year.valueChanged.connect(self._update)
        self._update()

    def chosen(self) -> tuple[int, int]:
        return self.sp_year.value(), self.cb_month.currentIndex() + 1

    def _update(self) -> None:
        y, m = self.chosen()
        ok = self.bb.button(QDialogButtonBox.StandardButton.Ok)
        if (y, m) == self.current:
            self.hint.setText("That is the month already on screen. Use Regenerate Current Month for it.")
            ok.setEnabled(False)
            return
        ok.setEnabled(True)
        try:
            self.hint.setText(self.session.continuity_hint(y, m))
        except Exception:  # a hint must never block the dialog
            self.hint.setText(f"Generates {date(y, m, 1):%B %Y}.")
