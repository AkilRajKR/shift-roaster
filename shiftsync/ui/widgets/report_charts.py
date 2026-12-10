"""Small, self-explaining charts for the Monthly Report window.

Every widget draws only the numbers it is given (from `services.report.build_visual`) and nothing else. Titles and
captions live in `ChartCard`, so all charts share one alignment: question as the title, one plain sentence on how to
read it, then the picture. No chart contains jargon a new team member would have to look up.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolTip, QVBoxLayout, QWidget

from ...domain.shift import SHIFT_DEFS, Shift
from ...services.report import Delta, Finding, GridCell
from .. import theme
from .charts import _col as shift_color
from .insight_views import heat_colors

PAD = 6.0


class _Hover(QWidget):
    """Mixin base: remembers the rectangles it painted and shows their tooltip text."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self._hit: list[tuple[QRectF, str]] = []

    def mouseMoveEvent(self, e) -> None:
        for r, txt in self._hit:
            if r.contains(e.position()):
                QToolTip.showText(e.globalPosition().toPoint(), txt, self)
                return
        QToolTip.hideText()


def _nice_max(v: float) -> float:
    if v <= 0:
        return 1.0
    for step in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000):
        if v <= step * 4:
            return float(-(-v // step) * step)
    return float(v)


class StackedColumns(_Hover):
    """Vertical columns; each column may be split into coloured parts (one colour key per part)."""

    def __init__(self, keys: tuple[str, ...], names: tuple[str, ...], parent=None):
        super().__init__(parent)
        self.keys, self.names = keys, names
        self.data: list[tuple[str, tuple[int, ...]]] = []
        self.setMinimumHeight(210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_data(self, data) -> None:
        self.data = list(data)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = theme.tokens()
        self._hit = []
        if not self.data:
            return
        left, bottom, top = 36.0, 24.0, 8.0
        plot = QRectF(left, top, self.width() - left - PAD, self.height() - top - bottom)
        mx = _nice_max(max(sum(v) for _, v in self.data))
        p.setPen(QPen(QColor(t.border), 1))
        for i in range(3):
            y = plot.bottom() - plot.height() * i / 2
            p.drawLine(plot.left(), y, plot.right(), y)
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(0, y - 8, left - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{mx * i / 2:g}")
            p.setPen(QPen(QColor(t.border), 1))
        n = len(self.data)
        slot = plot.width() / n
        bw = min(56.0, slot * 0.62)
        for k, (label, vals) in enumerate(self.data):
            x = plot.left() + slot * k + (slot - bw) / 2
            y = plot.bottom()
            for j, v in enumerate(vals):
                h = plot.height() * v / mx
                if h <= 0:
                    continue
                rect = QRectF(x, y - h, bw, h)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(shift_color(self.keys[j]))
                p.drawRect(rect)
                if h >= 17:
                    p.setPen(QColor("#FFFFFF") if t.name != "dark" else QColor(t.cells[self.keys[j]][1]))
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, f"{v}")
                self._hit.append((rect, f"{label}: {self.names[j]} = {v}"))
                y -= h
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(plot.left() + slot * k, plot.bottom() + 4, slot, 16), Qt.AlignmentFlag.AlignCenter, label)


class ShareBars(_Hover):
    """Horizontal bars, one row per item, optionally split by shift; the total is written at the end of each bar."""

    ROW = 28.0
    LIMIT = 10

    def __init__(self, keys: tuple[str, ...], names: tuple[str, ...], unit: str = "", decimals: int = 0, parent=None):
        super().__init__(parent)
        self.keys, self.names, self.unit, self.decimals = keys, names, unit, decimals
        self.rows: list[tuple[str, tuple[float, ...]]] = []
        self.hidden = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(int(self.ROW * 3))

    def set_rows(self, rows) -> None:
        rows = list(rows)
        self.hidden = max(0, len(rows) - self.LIMIT)
        self.rows = sorted(rows, key=lambda r: -sum(r[1]))[: self.LIMIT] if self.hidden else rows
        self.setMinimumHeight(int(self.ROW * (len(self.rows) + (1 if self.hidden else 0))) + 6)
        self.update()

    def _fmt(self, v: float) -> str:
        return f"{v:,.{self.decimals}f}"

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = theme.tokens()
        self._hit = []
        if not self.rows:
            return
        fm = QFontMetrics(self.font())
        lab_w = min(170.0, max(fm.horizontalAdvance(n) for n, _ in self.rows) + 12.0)
        val_w = max(fm.horizontalAdvance(self._fmt(sum(v))) for _, v in self.rows) + 10.0
        plot_w = max(20.0, self.width() - lab_w - val_w - PAD)
        mx = max(sum(v) for _, v in self.rows) or 1.0
        for i, (name, vals) in enumerate(self.rows):
            y = 3.0 + i * self.ROW
            p.setPen(QColor(t.text))
            p.drawText(QRectF(0, y, lab_w - 8, self.ROW), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(name, Qt.TextElideMode.ElideRight, int(lab_w - 10)))
            x = lab_w
            for j, v in enumerate(vals):
                w = plot_w * v / mx
                if w <= 0:
                    continue
                rect = QRectF(x, y + 5, w, self.ROW - 10)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(shift_color(self.keys[j]))
                p.drawRoundedRect(rect, 3, 3)
                self._hit.append((rect, f"{name}: {self.names[j]} = {self._fmt(v)} {self.unit}".rstrip()))
                x += w
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(x + 6, y, val_w + 20, self.ROW), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       self._fmt(sum(vals)))
        if self.hidden:
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(lab_w, 3.0 + len(self.rows) * self.ROW, plot_w, self.ROW),
                       Qt.AlignmentFlag.AlignVCenter, f"and {self.hidden} more, see the Excel report")


class CoverageGrid(_Hover):
    """Teams down the side, weeks across the top; the colour of each square says whether the team is covered that week."""

    CELL_H = 32.0
    HEAD = 24.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.teams: tuple[str, ...] = ()
        self.weeks: tuple[str, ...] = ()
        self.cells: dict[tuple[int, int], GridCell] = {}
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(110)

    def set_grid(self, teams, weeks, cells) -> None:
        self.teams, self.weeks, self.cells = tuple(teams), tuple(weeks), dict(cells)
        self.setMinimumHeight(int(self.HEAD + (self.CELL_H + 4) * max(1, len(self.teams)) + 40))
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = theme.tokens()
        pal = heat_colors()
        self._hit = []
        if not self.teams or not self.weeks:
            return
        fm = QFontMetrics(self.font())
        lab_w = min(150.0, max(fm.horizontalAdvance(n) for n in self.teams) + 14.0)
        cw = min(92.0, (self.width() - lab_w - PAD) / len(self.weeks))
        bold = QFont(self.font())
        bold.setBold(True)
        for wi, w in enumerate(self.weeks):
            p.setPen(QColor(t.muted))
            p.drawText(QRectF(lab_w + wi * cw, 0, cw, self.HEAD), Qt.AlignmentFlag.AlignCenter, w)
        for ti, team in enumerate(self.teams):
            y = self.HEAD + ti * (self.CELL_H + 4)
            p.setPen(QColor(t.text))
            p.drawText(QRectF(0, y, lab_w - 10, self.CELL_H), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(team, Qt.TextElideMode.ElideRight, int(lab_w - 12)))
            for wi in range(len(self.weeks)):
                c = self.cells.get((ti, wi))
                rect = QRectF(lab_w + wi * cw + 2, y, cw - 4, self.CELL_H)
                if c is None:
                    continue
                bg, fg = pal[c.status]
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(bg))
                p.drawRoundedRect(rect, 5, 5)
                p.setPen(QColor(fg))
                p.setFont(bold)
                p.drawText(rect, Qt.AlignmentFlag.AlignCenter, c.text)
                p.setFont(self.font())
                self._hit.append((rect, c.tip))
        # key: what each colour means, in the same colours as the squares
        key = (("OK", "GREEN", "as planned"), ("-1", "YELLOW", "a little short"), ("-2", "RED", "short"),
               ("+1", "BLUE", "extra"), ("n/a", "GREY", "no target"))
        x = lab_w
        y = self.HEAD + len(self.teams) * (self.CELL_H + 4) + 8
        for txt, st, word in key:
            bg, fg = pal[st]
            chip = QRectF(x, y, 30, 18)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(bg))
            p.drawRoundedRect(chip, 4, 4)
            p.setPen(QColor(fg))
            p.drawText(chip, Qt.AlignmentFlag.AlignCenter, txt)
            p.setPen(QColor(t.muted))
            wtxt = QRectF(x + 34, y, fm.horizontalAdvance(word) + 6, 18)
            p.drawText(wtxt, Qt.AlignmentFlag.AlignVCenter, word)
            x += 34 + fm.horizontalAdvance(word) + 18


class ShiftKey(QWidget):
    """The three shifts with their real times, so nobody has to guess what S1, S2 and S3 mean."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        cap = QLabel("Shifts")
        cap.setObjectName("muted")
        lay.addWidget(cap)
        self.chips: list[QLabel] = []
        for sh in (Shift.S1, Shift.S2, Shift.S3):
            d = SHIFT_DEFS[sh]
            lab = QLabel(f"  {sh.value}  {d.label}  {d.text}  ")
            lab.setToolTip(f"{sh.value} is the {d.label.lower()} shift, {d.text}. Each shift is 9 h 15 min.")
            self.chips.append(lab)
            lay.addWidget(lab)
        lay.addStretch(1)
        self.restyle()

    def restyle(self) -> None:
        t = theme.tokens()
        for lab, code in zip(self.chips, ("S1", "S2", "S3"), strict=True):
            bg, fg = t.cells[code]
            lab.setStyleSheet(f"background:{bg}; color:{fg}; border-radius:9px; padding:3px 4px; font-weight:600;")


class ChartCard(QFrame):
    """A question as the title, one sentence on how to read the picture, then the picture."""

    def __init__(self, title: str, caption: str, body: QWidget, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(4)
        self.title = QLabel(title)
        self.title.setObjectName("h2")
        self.caption = QLabel(caption)
        self.caption.setObjectName("muted")
        self.caption.setWordWrap(True)
        self.body = body
        lay.addWidget(self.title)
        lay.addWidget(self.caption)
        lay.addSpacing(6)
        lay.addWidget(body, 1)


class DeltaTiles(QWidget):
    """This month against last month: the two numbers and the change, one small tile per measure."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(10)

    def set_deltas(self, deltas: list[Delta] | tuple[Delta, ...], prev_label: str, cur_label: str) -> None:
        while self.lay.count():
            it = self.lay.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        rs = theme.roles()
        t = theme.tokens()
        for d in deltas:
            tile = QFrame()
            tile.setObjectName("kpi")
            tile.setProperty("tone", "indigo")
            v = QVBoxLayout(tile)
            v.setContentsMargins(12, 8, 10, 8)
            v.setSpacing(1)
            pct = d.label.endswith("(%)")
            name = QLabel(d.label.replace(" (%)", ""))
            name.setObjectName("kpiLabel")
            cur = QLabel(f"{d.current:,.1f}%" if pct else f"{d.current:,.0f}")
            cur.setObjectName("kpiValue")
            diff = round(d.current - d.previous, 1)
            if diff == 0:
                txt, color = "no change", t.muted
            else:
                arrow = "▲" if diff > 0 else "▼"
                txt = f"{arrow} {abs(diff):,.1f}{'%' if pct else ''} {'more' if diff > 0 else 'less'} than {prev_label}"
                good = (diff > 0) if d.good_when == "up" else (diff < 0) if d.good_when == "down" else None
                color = t.muted if good is None else rs["success"].solid if good else rs["danger"].solid
            chg = QLabel(txt)
            chg.setStyleSheet(f"color:{color}; font-weight:600;")
            chg.setWordWrap(True)
            v.addWidget(name)
            v.addWidget(cur)
            v.addWidget(chg)
            self.lay.addWidget(tile, 1)
        _ = cur_label


class FindingList(QWidget):
    """What to look at: one plain sentence per item, with a coloured dot (never colour alone: the level is in the tooltip)."""

    WORD = {"bad": "Must fix", "warn": "Worth a look", "info": "For your information", "ok": "All good"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(6)

    def set_findings(self, findings: list[Finding] | tuple[Finding, ...]) -> None:
        while self.lay.count():
            it = self.lay.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
        rs = theme.roles()
        colour = {"bad": rs["danger"].solid, "warn": rs["warn"].solid, "info": rs["info"].solid, "ok": rs["success"].solid}
        for f in findings:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(10)
            dot = QLabel("●")
            dot.setStyleSheet(f"color:{colour[f.level]}; font-size:14px;")
            dot.setFixedWidth(16)
            dot.setToolTip(self.WORD[f.level])
            tag = QLabel(self.WORD[f.level])
            tag.setStyleSheet(f"color:{colour[f.level]}; font-weight:700;")
            tag.setFixedWidth(130)
            msg = QLabel(f.text)
            msg.setWordWrap(True)
            msg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            h.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            h.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
            h.addWidget(msg, 1)
            self.lay.addWidget(row)
