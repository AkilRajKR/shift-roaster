"""Offline QPainter charts. They draw ONLY real in-memory data and show 'N/A' / empty states otherwise."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from .. import theme

SHIFT_KEYS = ("S1", "S2", "S3")


_SHIFT_INDEX = {"S1": 0, "S2": 1, "S3": 2}


def _col(code: str) -> QColor:
    """Bar colour: the strong shift colour (river / sun / dusk) for S1-S3, the cell colour for anything else."""
    t = theme.tokens()
    if code in _SHIFT_INDEX:
        return QColor(t.arc[_SHIFT_INDEX[code]])
    bg = QColor(t.cells[code][0])
    return bg if t.name == "dark" else bg.darker(118)


def label_on(code: str) -> QColor:
    """A readable label colour on top of _col(code): dark ink on light bars, white on dark ones."""
    c = _col(code)
    lum = 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()
    return QColor("#14221A") if lum > 0.5 else QColor("#FFFFFF")


class _Base(QWidget):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.title = title
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self._hit: list[tuple[QRectF, str]] = []

    def _frame(self, p: QPainter) -> QRectF:
        t = theme.tokens()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QColor(t.text))
        f = QFont(self.font())
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(12, 6, self.width() - 24, 20), Qt.AlignmentFlag.AlignVCenter, self.title)
        p.setFont(self.font())
        return QRectF(12, 30, self.width() - 24, self.height() - 38)

    def _empty(self, p: QPainter, r: QRectF, msg: str) -> None:
        p.setPen(QColor(theme.tokens().muted))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, msg)

    def _legend(self, p: QPainter, x: float, y: float) -> None:
        t = theme.tokens()
        for key in SHIFT_KEYS:
            p.setBrush(_col(key))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(x, y + 3, 10, 10), 2, 2)
            p.setPen(QColor(t.muted))
            p.drawText(QPointF(x + 14, y + 12), key)
            x += 40

    def mouseMoveEvent(self, e) -> None:
        for r, txt in self._hit:
            if r.contains(e.position()):
                QToolTip.showText(e.globalPosition().toPoint(), txt, self)
                return
        QToolTip.hideText()


class StackedBarChart(_Base):
    """Vertical stacked bars: one bar per category, stacks = S1/S2/S3."""

    def __init__(self, title: str, parent=None):
        super().__init__(title, parent)
        self.data: list[tuple[str, tuple[int, int, int]]] = []

    def set_data(self, data) -> None:
        self.data = list(data)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        r = self._frame(p)
        t = theme.tokens()
        self._hit = []
        if not self.data or not any(sum(v) for _, v in self.data):
            self._empty(p, r, "N/A - no roster generated yet")
            return
        self._legend(p, r.right() - 130, r.top() - 28)
        left, bottom = 34, 22
        plot = QRectF(r.left() + left, r.top() + 6, r.width() - left, r.height() - bottom - 6)
        mx = max(sum(v) for _, v in self.data)
        p.setPen(QPen(QColor(t.border), 1))
        for i in range(5):
            y = plot.bottom() - plot.height() * i / 4
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(r.left(), y - 8, left - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{mx * i / 4:.0f}")
            p.setPen(QPen(QColor(t.border), 1))
        n = len(self.data)
        slot = plot.width() / n
        bw = min(46.0, slot * 0.66)
        for k, (label, vals) in enumerate(self.data):
            x = plot.left() + slot * k + (slot - bw) / 2
            y = plot.bottom()
            for i, key in enumerate(SHIFT_KEYS):
                h = plot.height() * vals[i] / mx if mx else 0
                if h <= 0:
                    continue
                rect = QRectF(x, y - h, bw, h)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_col(key))
                p.drawRect(rect)
                if h >= 14:
                    p.setPen(label_on(key))
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{vals[i]}")
                self._hit.append((rect, f"{label}: {key} = {vals[i]}"))
                y -= h
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(plot.left() + slot * k, plot.bottom() + 3, slot, 16), Qt.AlignmentFlag.AlignCenter, label)


class HBarChart(_Base):
    """Horizontal bars (optionally stacked S1/S2/S3) with labels; used for team/location and gap charts."""

    def __init__(self, title: str, stacked: bool = True, unit: str = "", parent=None):
        super().__init__(title, parent)
        self.stacked = stacked
        self.unit = unit
        self.rows: list[tuple[str, tuple[int, ...]]] = []
        self.empty_msg = "N/A - no roster generated yet"
        self.color_code = "S2"

    def set_rows(self, rows, empty_msg: str | None = None) -> None:
        self.rows = list(rows)
        if empty_msg:
            self.empty_msg = empty_msg
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        r = self._frame(p)
        t = theme.tokens()
        self._hit = []
        rows = self.rows[:12]
        if not rows or not any(sum(v) for _, v in rows):
            self._empty(p, r, self.empty_msg)
            return
        if self.stacked:
            self._legend(p, r.right() - 130, r.top() - 28)
        fm = QFontMetrics(self.font())
        lab_w = min(150, max(fm.horizontalAdvance(n) for n, _ in rows) + 8)
        plot = QRectF(r.left() + lab_w, r.top() + 2, r.width() - lab_w - 44, r.height() - 4)
        mx = max(sum(v) for _, v in rows) or 1
        rh = min(26.0, plot.height() / len(rows))
        for i, (name, vals) in enumerate(rows):
            y = plot.top() + i * rh
            p.setPen(QColor(t.text))
            p.drawText(QRectF(r.left(), y, lab_w - 6, rh), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(name, Qt.TextElideMode.ElideRight, int(lab_w - 8)))
            x = plot.left()
            total = sum(vals)
            for j, v in enumerate(vals):
                w = plot.width() * v / mx
                if w <= 0:
                    continue
                key = SHIFT_KEYS[j] if self.stacked else self.color_code
                rect = QRectF(x, y + 3, w, rh - 6)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_col(key))
                p.drawRoundedRect(rect, 2, 2)
                self._hit.append((rect, f"{name}: {SHIFT_KEYS[j] if self.stacked else self.unit} = {v}"))
                x += w
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(x + 4, y, 60, rh), Qt.AlignmentFlag.AlignVCenter, f"{total}")


class HistogramChart(_Base):
    """Rotation balance: how many employees worked N weeks of S1 / S2 / S3."""

    def __init__(self, title: str, parent=None):
        super().__init__(title, parent)
        self.balance: dict[str, tuple[int, int, int]] = {}

    def set_balance(self, balance) -> None:
        self.balance = dict(balance)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        r = self._frame(p)
        t = theme.tokens()
        self._hit = []
        if not self.balance:
            self._empty(p, r, "N/A - no roster generated yet")
            return
        n = len(self.balance)
        totals = [sum(v[i] for v in self.balance.values()) for i in range(3)]
        spread = [(min(v[i] for v in self.balance.values()), max(v[i] for v in self.balance.values())) for i in range(3)]
        mx = max(max(v) for v in self.balance.values()) or 1
        self._legend(p, r.right() - 130, r.top() - 28)
        plot = QRectF(r.left() + 8, r.top() + 4, r.width() - 16, r.height() - 30)
        slot = plot.width() / 3
        for i, key in enumerate(SHIFT_KEYS):
            counts = [0] * (mx + 1)
            for v in self.balance.values():
                counts[v[i]] += 1
            top = max(counts) or 1
            bw = min(26.0, (slot - 20) / (mx + 1))
            x0 = plot.left() + slot * i + 10
            for w, c in enumerate(counts):
                h = (plot.height() - 22) * c / top
                rect = QRectF(x0 + w * (bw + 2), plot.bottom() - 18 - h, bw, h)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_col(key))
                p.drawRect(rect)
                p.setPen(QColor(t.muted))
                p.drawText(QRectF(rect.left() - 3, plot.bottom() - 17, bw + 6, 14), Qt.AlignmentFlag.AlignCenter, str(w))
                self._hit.append((rect, f"{c} employee(s) worked {w} week(s) on {key}"))
            p.setPen(QColor(t.text))
            p.drawText(QRectF(x0, plot.top() - 2, slot - 10, 16), Qt.AlignmentFlag.AlignLeft,
                       f"{key}: min {spread[i][0]} / max {spread[i][1]} wks")
        _ = (n, totals)
