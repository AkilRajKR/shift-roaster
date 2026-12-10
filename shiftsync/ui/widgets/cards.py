"""Reusable dashboard widgets: KPI cards, banners, mini calendar, drop zone."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ...scheduling.calendar_utils import MonthInfo
from .. import theme


class KpiCard(QFrame):
    clicked = Signal()  # emitted for a click or Enter/Space when the card has a drill-down

    def __init__(self, label: str, parent=None):
        super().__init__(parent)
        self.setObjectName("kpi")
        self._drill = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 8, 10)
        lay.setSpacing(2)
        self.value = QLabel("N/A")
        self.value.setObjectName("kpiValue")
        self.caption = QLabel(label)
        self.caption.setObjectName("kpiLabel")
        self.caption.setWordWrap(True)
        self.sub = QLabel("")
        self.sub.setObjectName("muted")
        self.sub.setWordWrap(True)
        lay.addWidget(self.value)
        lay.addWidget(self.caption)
        lay.addWidget(self.sub)
        self.setMinimumWidth(140)

    def set_tone(self, tone: str) -> None:
        """Colour of the left accent (teal, indigo, amber, coral, emerald); styled by the theme."""
        self.setProperty("tone", tone)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_drill(self, on: bool, hint: str = "") -> None:
        """Make the card clickable (drill-down to the people / dates behind the number)."""
        self._drill = on
        self.setProperty("drill", "true" if on else "false")  # only clickable cards react to hover
        self.style().unpolish(self)
        self.style().polish(self)
        self.setCursor(Qt.CursorShape.PointingHandCursor if on else Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if on else Qt.FocusPolicy.NoFocus)
        self.setToolTip(hint if on else "")

    def mousePressEvent(self, e) -> None:
        if self._drill and e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)

    def keyPressEvent(self, e) -> None:
        if self._drill and e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit()
            return
        super().keyPressEvent(e)

    def set_value(self, v, sub: str = "") -> None:
        self.value.setText("N/A" if v is None else str(v))
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))
        self.setAccessibleName(f"{self.caption.text()}: {self.value.text()}")


class Banner(QFrame):
    """Validation/status banner: severity icon-word + message (never colour alone)."""

    ICON = {"error": "ERROR", "warn": "WARNING", "ok": "OK", "info": "INFO"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        self.tag = QLabel()
        self.tag.setStyleSheet("font-weight:700;")
        self.msg = QLabel()
        self.msg.setWordWrap(True)
        self.msg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self.tag)
        lay.addWidget(self.msg, 1)
        self.hide()

    def show_message(self, kind: str, text: str) -> None:
        self.setObjectName({"error": "bannerError", "warn": "bannerWarn", "ok": "bannerOk", "info": "bannerInfo"}[kind])
        self.style().unpolish(self)
        self.style().polish(self)
        self.tag.setText(self.ICON[kind])
        self.msg.setText(text)
        self.setAccessibleName(f"{self.ICON[kind]}: {text}")
        self.show()


class MiniCalendar(QWidget):
    """Month calendar for the selected month: weekday labels, weekend shading, Monday week bars."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.info: MonthInfo | None = None
        self.setMinimumSize(250, 200)

    def set_info(self, info: MonthInfo | None) -> None:
        self.info = info
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = theme.tokens()
        if self.info is None:
            return
        info = self.info
        W, H = self.width(), self.height()
        head = 22
        cw = W / 7
        rows = len(info.weeks)
        ch = (H - head) / max(rows, 1)
        names = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
        for i, n in enumerate(names):
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(i * cw, 0, cw, head), Qt.AlignmentFlag.AlignCenter, n)
        for r, w in enumerate(info.weeks):
            for d in w.dates:
                col = d.weekday()
                rect = QRectF(col * cw + 2, head + r * ch + 2, cw - 4, ch - 4)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(t.cells["WO"][0]) if d.weekday() >= 5 else QColor(t.surface2))
                p.drawRoundedRect(rect, 5, 5)
                p.setPen(QColor(t.cells["WO"][1]) if d.weekday() >= 5 else QColor(t.text))
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(d.day))
            if col_first := w.dates[0].weekday() == 0:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(t.accent))
                p.drawRect(QRectF(0, head + r * ch + 6, 2.5, ch - 12))
            _ = col_first


class DropZone(QFrame):
    """Accepts a dragged .xlsx file; emits the local path."""

    file_dropped = Signal(str)
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setAcceptDrops(True)
        self.setMinimumHeight(110)
        lay = QVBoxLayout(self)
        self.title = QLabel("Drop your Excel workbook here")
        self.title.setObjectName("h2")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint = QLabel("or use 'Choose workbook...'. Only .xlsx files; nothing leaves this computer.")
        self.hint.setObjectName("muted")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title)
        lay.addWidget(self.hint)
        self.setAccessibleName("Drop zone for an Excel workbook")

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls() and any(u.toLocalFile().lower().endswith(".xlsx") for u in e.mimeData().urls()):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e) -> None:
        for u in e.mimeData().urls():
            if u.toLocalFile().lower().endswith(".xlsx"):
                self.file_dropped.emit(u.toLocalFile())
                return


def fmt_month(d: date) -> str:
    return f"{d:%B %Y}"
