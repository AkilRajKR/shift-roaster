"""Hand-drawn vector icons (QPainter) - fully offline, theme-aware, no image assets."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def _canvas(size: int):
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    return pm, p


def make_icon(kind: str, color: str = "#FFFFFF", size: int = 20) -> QIcon:
    pm, p = _canvas(size)
    c = QColor(color)
    pen = QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    s = float(size)
    draw_glyph(p, kind, QRectF(2, 2, s - 4, s - 4), c)
    p.end()
    return QIcon(pm)


def draw_glyph(p: QPainter, kind: str, r: QRectF, c: QColor) -> None:
    """Draw glyph ``kind`` inside rect ``r`` using the current pen colour ``c``."""
    x, y, w, h = r.x(), r.y(), r.width(), r.height()
    cx, cy = r.center().x(), r.center().y()
    p.setBrush(Qt.BrushStyle.NoBrush)
    if kind == "overview":
        for i in range(2):
            for j in range(2):
                p.drawRoundedRect(QRectF(x + i * (w / 2 + 0.5), y + j * (h / 2 + 0.5), w / 2 - 1.5, h / 2 - 1.5), 2, 2)
    elif kind == "import":
        p.drawLine(QPointF(cx, y), QPointF(cx, y + h * 0.62))
        p.drawLine(QPointF(cx, y + h * 0.62), QPointF(cx - w * 0.22, y + h * 0.4))
        p.drawLine(QPointF(cx, y + h * 0.62), QPointF(cx + w * 0.22, y + h * 0.4))
        p.drawLine(QPointF(x, y + h * 0.86), QPointF(x + w, y + h * 0.86))
    elif kind == "calendar":
        p.drawRoundedRect(QRectF(x, y + 2, w, h - 2), 2.5, 2.5)
        p.drawLine(QPointF(x, y + h * 0.35), QPointF(x + w, y + h * 0.35))
        p.drawLine(QPointF(x + w * 0.3, y), QPointF(x + w * 0.3, y + 4))
        p.drawLine(QPointF(x + w * 0.7, y), QPointF(x + w * 0.7, y + 4))
    elif kind == "rotation":
        path = QPainterPath()
        path.arcMoveTo(QRectF(x + 1, y + 1, w - 2, h - 2), 40)
        path.arcTo(QRectF(x + 1, y + 1, w - 2, h - 2), 40, 280)
        p.drawPath(path)
        p.drawLine(QPointF(x + w * 0.85, y + h * 0.1), QPointF(x + w * 0.88, y + h * 0.38))
        p.drawLine(QPointF(x + w * 0.88, y + h * 0.38), QPointF(x + w * 0.6, y + h * 0.3))
    elif kind == "settings":
        for k, yy in enumerate((0.2, 0.5, 0.8)):
            p.drawLine(QPointF(x, y + h * yy), QPointF(x + w, y + h * yy))
            p.setBrush(c)
            p.drawEllipse(QPointF(x + w * (0.3, 0.7, 0.45)[k], y + h * yy), 2.2, 2.2)
            p.setBrush(Qt.BrushStyle.NoBrush)
    elif kind == "sun":
        p.drawEllipse(QPointF(cx, cy), w * 0.2, w * 0.2)
        for k in range(8):
            import math
            a = k * math.pi / 4
            p.drawLine(QPointF(cx + math.cos(a) * w * 0.34, cy + math.sin(a) * w * 0.34),
                       QPointF(cx + math.cos(a) * w * 0.48, cy + math.sin(a) * w * 0.48))
    elif kind == "moon":
        path = QPainterPath()
        path.addEllipse(QRectF(x + 1, y + 1, w - 2, h - 2))
        cut = QPainterPath()
        cut.addEllipse(QRectF(x + w * 0.3, y - h * 0.05, w * 0.8, h * 0.8))
        p.setBrush(c)
        p.drawPath(path.subtracted(cut))
    elif kind == "help":
        p.drawEllipse(QRectF(x, y, w, h))
        p.drawText(QRectF(x, y, w, h), Qt.AlignmentFlag.AlignCenter, "?")
    elif kind == "download":
        p.drawLine(QPointF(cx, y), QPointF(cx, y + h * 0.65))
        p.drawLine(QPointF(cx, y + h * 0.65), QPointF(cx - w * 0.22, y + h * 0.43))
        p.drawLine(QPointF(cx, y + h * 0.65), QPointF(cx + w * 0.22, y + h * 0.43))
        p.drawRoundedRect(QRectF(x, y + h * 0.78, w, h * 0.2), 1, 1)
    # --- shift glyphs for table cells (filled, tiny) ---
    elif kind == "S1":  # sun
        p.setBrush(c)
        p.drawEllipse(QPointF(cx, cy), w * 0.28, w * 0.28)
    elif kind in ("S2", "S2A"):  # half sun (sunset)
        p.setBrush(c)
        p.drawPie(QRectF(x, y, w, h), 0, 180 * 16)
    elif kind == "S3":  # crescent
        path = QPainterPath()
        path.addEllipse(QRectF(x, y, w, h))
        cut = QPainterPath()
        cut.addEllipse(QRectF(x + w * 0.3, y - h * 0.1, w * 0.85, h * 0.85))
        p.setBrush(c)
        p.drawPath(path.subtracted(cut))
    elif kind == "WO":  # dash
        p.drawLine(QPointF(x + w * 0.2, cy), QPointF(x + w * 0.8, cy))
    elif kind in ("LV", "XO"):  # leaf / diamond
        p.setBrush(c)
        path = QPainterPath()
        path.moveTo(cx, y)
        path.lineTo(x + w, cy)
        path.lineTo(cx, y + h)
        path.lineTo(x, cy)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "NA":
        p.drawLine(QPointF(x + w * 0.2, y + h * 0.2), QPointF(x + w * 0.8, y + h * 0.8))


def logo_icon(size: int = 32) -> QIcon:
    pm, p = _canvas(size)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#2F6FDE"))
    p.drawRoundedRect(QRectF(1, 1, size - 2, size - 2), 8, 8)
    p.setPen(QPen(QColor("#FFFFFF"), 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    r = QRectF(7, 7, size - 14, size - 14)
    path = QPainterPath()
    path.arcMoveTo(r, 30)
    path.arcTo(r, 30, 300)
    p.drawPath(path)
    p.drawLine(QPointF(size * 0.74, size * 0.17), QPointF(size * 0.8, size * 0.38))
    p.drawLine(QPointF(size * 0.8, size * 0.38), QPointF(size * 0.58, size * 0.34))
    p.end()
    return QIcon(pm)
