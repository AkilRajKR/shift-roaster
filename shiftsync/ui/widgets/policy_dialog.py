"""Quick weekend-policy chooser shown when Generate is pressed before a policy was selected.

The choice is still explicit (the app never guesses); this just saves a trip to Settings.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QRadioButton,
    QVBoxLayout,
)

from ...domain.policies import FridayMode, WeekendPolicy


class WeekendPolicyDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose the weekend policy")
        self.setMinimumWidth(720)
        lay = QVBoxLayout(self)
        intro = QLabel(
            "A Friday evening shift (S2) ends at 00:30 on Saturday, but Saturday is a weekly off.\n"
            "ShiftFlow never guesses this - please choose how it should be handled:")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        self.strict = QRadioButton("Strict calendar weekend (recommended): Saturday and Sunday are fully work-free")
        self.strict.setChecked(True)
        lay.addWidget(self.strict)
        self.friday = QComboBox()
        self.friday.addItem("Friday S2 becomes S2A and ends 23:45 (approved alternate timing)", FridayMode.ALTERNATE.value)
        self.friday.addItem("Friday S2 is an approved exception off (XO)", FridayMode.EXEMPT.value)
        self.friday.addItem("No Friday rule (S2 is not possible in weeks that contain a Friday)", FridayMode.NONE.value)
        lay.addWidget(self.friday)

        self.roster = QRadioButton("Roster-date weekend: a shift belongs to its start day; the 00:30 Saturday tail is accepted")
        lay.addWidget(self.roster)
        self.ack = QCheckBox("I acknowledge Friday S2 ends on Saturday at 00:30")
        lay.addWidget(self.ack)

        self.bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.bb.button(QDialogButtonBox.StandardButton.Ok).setText("Use this and generate")
        self.bb.accepted.connect(self.accept)
        self.bb.rejected.connect(self.reject)
        lay.addWidget(self.bb)
        for w in (self.strict, self.roster, self.ack):
            w.toggled.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        self.friday.setEnabled(self.strict.isChecked())
        self.ack.setEnabled(self.roster.isChecked())
        ok = self.bb.button(QDialogButtonBox.StandardButton.Ok)
        ok.setEnabled(self.strict.isChecked() or self.ack.isChecked())

    def choice(self) -> tuple[WeekendPolicy, FridayMode, bool]:
        if self.strict.isChecked():
            return WeekendPolicy.STRICT_CALENDAR, FridayMode(self.friday.currentData()), False
        return WeekendPolicy.ROSTER_DATE, FridayMode.NONE, True
