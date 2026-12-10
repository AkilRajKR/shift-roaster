"""QTableView with frozen leading columns (Qt's frozen-column pattern, generalised to N columns)."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyledItemDelegate, QTableView

from ...domain.shift import ALL_CODES
from .. import theme
from ..icons import draw_glyph


class ShiftCellDelegate(QStyledItemDelegate):
    """Paints background + glyph + TEXT CODE (colour is never the only cue)."""

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        code = index.data(Qt.ItemDataRole.DisplayRole)
        bg = index.data(Qt.ItemDataRole.BackgroundRole)
        if not (isinstance(code, str) and code in ALL_CODES and bg is not None):
            super().paint(painter, option, index)
            return
        t = theme.tokens()
        fg = QColor(t.cells[code][1])
        painter.save()
        painter.fillRect(option.rect, bg)
        r = option.rect
        gl = 8
        from PySide6.QtCore import QRectF
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(fg)
        if r.width() >= 30:
            draw_glyph(painter, code, QRectF(r.left() + 3, r.center().y() - gl / 2, gl, gl), fg)
            from PySide6.QtCore import QRect
            painter.drawText(QRect(r.left() + gl + 4, r.top(), r.width() - gl - 5, r.height()),
                             Qt.AlignmentFlag.AlignCenter, code)
        else:
            painter.drawText(r, Qt.AlignmentFlag.AlignCenter, code)
        if option.state & option.state.__class__.State_Selected:
            painter.setPen(QColor(t.accent))
            painter.drawRect(r.adjusted(1, 1, -2, -2))
            painter.drawRect(r.adjusted(2, 2, -3, -3))
        painter.restore()


class FrozenTableView(QTableView):
    def __init__(self, n_frozen: int = 4, parent=None):
        super().__init__(parent)
        self.n_frozen = n_frozen
        self._frozen = QTableView(self)
        self._ready = False
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(26)
        self.horizontalHeader().setMinimumSectionSize(24)
        self.horizontalHeader().setHighlightSections(False)
        self.setWordWrap(False)
        self.setShowGrid(True)

    # ------------------------------------------------------------------
    def setModel(self, model) -> None:
        super().setModel(model)
        f = self._frozen
        f.setModel(model)
        f.setSelectionModel(self.selectionModel())
        f.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        f.verticalHeader().hide()
        f.verticalHeader().setDefaultSectionSize(self.verticalHeader().defaultSectionSize())
        f.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        f.horizontalHeader().setHighlightSections(False)
        f.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        f.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        f.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        f.setStyleSheet("QTableView { border: none; border-right: 2px solid %s; }" % theme.tokens().border)
        f.setSortingEnabled(False)
        f.horizontalHeader().setSortIndicatorShown(False)
        f.horizontalHeader().setSectionsClickable(True)
        f.setWordWrap(False)
        f.show()
        self.viewport().stackUnder(f)
        if not self._ready:
            self.horizontalHeader().sectionResized.connect(self._section_resized)
            self.verticalHeader().sectionResized.connect(self._row_resized)
            f.verticalScrollBar().valueChanged.connect(self.verticalScrollBar().setValue)
            self.verticalScrollBar().valueChanged.connect(f.verticalScrollBar().setValue)
            self._ready = True
        model.modelReset.connect(self._after_reset)
        model.layoutChanged.connect(self._sync_all)
        self._after_reset()

    def frozen_view(self) -> QTableView:
        return self._frozen

    def _after_reset(self) -> None:
        m = self.model()
        for c in range(m.columnCount()):
            self._frozen.setColumnHidden(c, c >= self.n_frozen)
        self._sync_all()

    def _sync_all(self) -> None:
        for c in range(min(self.n_frozen, self.model().columnCount())):
            self._frozen.setColumnWidth(c, self.columnWidth(c))
        self._update_geometry()

    def refresh_style(self) -> None:
        self._frozen.setStyleSheet("QTableView { border: none; border-right: 2px solid %s; }" % theme.tokens().border)

    def _section_resized(self, logical: int, _old: int, new: int) -> None:
        if logical < self.n_frozen:
            self._frozen.setColumnWidth(logical, new)
            self._update_geometry()

    def _row_resized(self, logical: int, _old: int, new: int) -> None:
        self._frozen.setRowHeight(logical, new)

    def _update_geometry(self) -> None:
        w = sum(self.columnWidth(c) for c in range(min(self.n_frozen, self.model().columnCount() if self.model() else 0)))
        fw = self.frameWidth()
        self._frozen.setGeometry(fw, fw, w, self.viewport().height() + self.horizontalHeader().height())

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        if self.model():
            self._update_geometry()

    def moveCursor(self, action, modifiers):
        cur = super().moveCursor(action, modifiers)
        fw = sum(self.columnWidth(c) for c in range(self.n_frozen))
        if action == QAbstractItemView.CursorAction.MoveLeft and cur.column() >= self.n_frozen \
                and self.visualRect(cur).topLeft().x() < fw:
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + self.visualRect(cur).topLeft().x() - fw)
        return cur

    def scrollTo(self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible) -> None:
        if index.column() >= self.n_frozen:
            super().scrollTo(index, hint)

    def set_date_columns_hidden(self, first: int, last: int, visible_from: int, visible_to: int) -> None:
        """Week view: show only date columns in [visible_from, visible_to] (no data is altered)."""
        for c in range(first, last + 1):
            self.setColumnHidden(c, not (visible_from <= c <= visible_to))
        self._update_geometry()
