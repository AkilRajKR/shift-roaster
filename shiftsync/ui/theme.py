"""Design tokens, QSS and theme switching (light/dark). Theme lives only in memory (or follows the OS)."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Tokens:
    name: str
    bg: str
    surface: str
    surface2: str
    border: str
    text: str
    muted: str
    accent: str
    accent_text: str
    nav: str
    nav_text: str
    nav_active: str
    danger: str
    warn: str
    ok: str
    grid: str
    weekend: str
    cells: dict[str, tuple[str, str]]  # code -> (background, foreground)


_LIGHT_CELLS = {
    "S1": ("#CFE3FA", "#0F3C69"), "S2": ("#FFE7A8", "#5E4200"), "S3": ("#DDD0F5", "#3A2578"),
    "S2A": ("#FFD98A", "#5E4200"), "WO": ("#E3E6EB", "#4B5565"), "LV": ("#F9D0C4", "#7A2E15"),
    "NA": ("#F0F1F4", "#7A8394"), "XO": ("#F4B183", "#6B2A0A"),
}
_DARK_CELLS = {
    "S1": ("#1F4C7F", "#E1EEFF"), "S2": ("#7A5A0E", "#FFEDB8"), "S3": ("#5B3FA0", "#EFE6FF"),
    "S2A": ("#8A6A12", "#FFEDB8"), "WO": ("#2A3345", "#AEB9CC"), "LV": ("#7A3B2A", "#FFDDD2"),
    "NA": ("#1D2536", "#7F8BA1"), "XO": ("#8B4A22", "#FFE0CC"),
}

LIGHT = Tokens("light", "#F3F5F9", "#FFFFFF", "#ECEFF5", "#D3D9E4", "#18202F", "#566177", "#1F5FD0", "#FFFFFF",
               "#14243F", "#C9D4E8", "#27406B", "#B3261E", "#9A5B00", "#17724A", "#E1E5EC", "#F1F3F7", _LIGHT_CELLS)
DARK = Tokens("dark", "#0E1522", "#162033", "#1D2A41", "#2C3B57", "#E7ECF6", "#9BA8BF", "#5B9BFF", "#0B1220",
              "#0A1220", "#B5C3DB", "#1F3558", "#FF8A80", "#FFC266", "#5FD6A0", "#26324A", "#1A2336", _DARK_CELLS)

_current = LIGHT


def tokens() -> Tokens:
    return _current


def system_prefers_dark() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        return False


def qss(t: Tokens) -> str:
    return f"""
* {{ font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 13px; }}
QMainWindow, QDialog, QWidget#page {{ background: {t.bg}; color: {t.text}; }}
QWidget {{ color: {t.text}; }}
QLabel {{ background: transparent; }}
QToolTip {{ background: {t.surface2}; color: {t.text}; border: 1px solid {t.border}; padding: 6px; }}
QFrame#card, QFrame#panel {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 10px; }}
QFrame#kpi {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 10px; }}
QLabel#kpiValue {{ font-size: 24px; font-weight: 700; color: {t.text}; }}
QLabel#kpiLabel {{ color: {t.muted}; font-size: 12px; }}
QLabel#h1 {{ font-size: 22px; font-weight: 700; }}
QLabel#h2 {{ font-size: 15px; font-weight: 650; }}
QLabel#muted {{ color: {t.muted}; }}
QFrame#topbar {{ background: {t.surface}; border-bottom: 1px solid {t.border}; }}
QFrame#sidebar {{ background: {t.nav}; }}
QLabel#brand {{ color: #FFFFFF; font-size: 17px; font-weight: 700; }}
QPushButton#nav {{ background: transparent; color: {t.nav_text}; text-align: left; padding: 10px 14px; border: none;
    border-radius: 8px; font-size: 13px; }}
QPushButton#nav:hover {{ background: {t.nav_active}; }}
QPushButton#nav:checked {{ background: {t.nav_active}; color: #FFFFFF; font-weight: 650; }}
QPushButton#nav:focus {{ border: 2px solid {t.accent}; }}
QPushButton {{ background: {t.surface2}; border: 1px solid {t.border}; border-radius: 7px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {t.accent}; }}
QPushButton:focus {{ border: 2px solid {t.accent}; }}
QPushButton:disabled {{ color: {t.muted}; background: {t.bg}; border-color: {t.border}; }}
QPushButton#primary {{ background: {t.accent}; color: {t.accent_text}; border: 1px solid {t.accent}; font-weight: 650; }}
QPushButton#primary:disabled {{ background: {t.surface2}; color: {t.muted}; border-color: {t.border}; }}
QPushButton#danger {{ color: {t.danger}; }}
QPushButton#icon {{ padding: 6px 9px; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit, QPlainTextEdit, QTextEdit {{
    background: {t.surface}; border: 1px solid {t.border}; border-radius: 6px; padding: 5px 8px;
    selection-background-color: {t.accent}; selection-color: {t.accent_text}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {{ border: 2px solid {t.accent}; }}
QComboBox QAbstractItemView {{ background: {t.surface}; color: {t.text}; selection-background-color: {t.accent};
    selection-color: {t.accent_text}; border: 1px solid {t.border}; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {t.muted}; border-radius: 4px; background: {t.surface}; }}
QCheckBox::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; }}
QCheckBox:focus {{ color: {t.accent}; }}
QTableView, QTableWidget, QTreeWidget, QListWidget {{ background: {t.surface}; alternate-background-color: {t.surface};
    gridline-color: {t.grid}; border: 1px solid {t.border}; border-radius: 8px;
    selection-background-color: {t.accent}; selection-color: {t.accent_text}; }}
QHeaderView::section {{ background: {t.surface2}; color: {t.text}; padding: 5px 6px; border: none;
    border-right: 1px solid {t.border}; border-bottom: 1px solid {t.border}; font-weight: 600; }}
QTableCornerButton::section {{ background: {t.surface2}; border: none; }}
QScrollBar:horizontal {{ background: {t.bg}; height: 12px; }} QScrollBar:vertical {{ background: {t.bg}; width: 12px; }}
QScrollBar::handle {{ background: {t.border}; border-radius: 5px; min-width: 24px; min-height: 24px; }}
QScrollBar::handle:hover {{ background: {t.muted}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QProgressBar {{ border: 1px solid {t.border}; border-radius: 6px; background: {t.surface2}; text-align: center; height: 14px; }}
QProgressBar::chunk {{ background: {t.accent}; border-radius: 5px; }}
QFrame#bannerError {{ background: {t.surface}; border: 1px solid {t.danger}; border-left: 5px solid {t.danger}; border-radius: 8px; }}
QFrame#bannerWarn {{ background: {t.surface}; border: 1px solid {t.warn}; border-left: 5px solid {t.warn}; border-radius: 8px; }}
QFrame#bannerOk {{ background: {t.surface}; border: 1px solid {t.ok}; border-left: 5px solid {t.ok}; border-radius: 8px; }}
QFrame#bannerInfo {{ background: {t.surface}; border: 1px solid {t.border}; border-left: 5px solid {t.accent}; border-radius: 8px; }}
QTabWidget::pane {{ border: 1px solid {t.border}; border-radius: 8px; background: {t.surface}; }}
QTabBar::tab {{ background: {t.surface2}; padding: 7px 14px; border: 1px solid {t.border}; border-bottom: none;
    border-top-left-radius: 7px; border-top-right-radius: 7px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {t.surface}; font-weight: 650; }}
QGroupBox {{ border: 1px solid {t.border}; border-radius: 8px; margin-top: 14px; padding: 12px 10px 8px 10px; background: {t.surface}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {t.muted}; font-weight: 650; }}
QMenu {{ background: {t.surface}; border: 1px solid {t.border}; }} QMenu::item:selected {{ background: {t.accent}; color: {t.accent_text}; }}
QStatusBar {{ background: {t.surface}; color: {t.muted}; }}
QSplitter::handle {{ background: {t.border}; }}
"""


def apply_theme(app: QApplication, mode: str) -> Tokens:
    """mode: 'light' | 'dark' | 'system'."""
    global _current
    dark = system_prefers_dark() if mode == "system" else mode == "dark"
    t = DARK if dark else LIGHT
    _current = t
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(t.bg))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(t.text))
    pal.setColor(QPalette.ColorRole.Base, QColor(t.surface))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(t.surface2))
    pal.setColor(QPalette.ColorRole.Text, QColor(t.text))
    pal.setColor(QPalette.ColorRole.Button, QColor(t.surface2))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(t.text))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(t.surface2))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(t.text))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(t.accent))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(t.accent_text))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(t.muted))
    app.setStyle("Fusion")
    app.setPalette(pal)
    app.setStyleSheet(qss(t))
    return t
