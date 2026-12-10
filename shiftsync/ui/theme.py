"""Design tokens, QSS and theme switching (light/dark). Theme lives only in memory (or follows the OS)."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QPushButton, QTabBar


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
    accent_hover: str = "#173F7E"
    title: str = "#14305C"  # headings
    head: str = "#ECEFF5"  # table header background
    head_text: str = "#18202F"
    sel: str = "#CFE0F8"  # selected row/cell
    sel_text: str = "#0F2A4F"
    tint: str = "#F5F8FD"  # alternate rows / hover
    bar: str = "#FFFFFF"  # top bar
    gold: str = "#D9A441"  # active-nav accent
    bg_ok: str = "#FFFFFF"
    bg_warn: str = "#FFFFFF"
    bg_err: str = "#FFFFFF"
    bg_info: str = "#FFFFFF"
    bg2: str = "#E1EAF1"  # bottom of the page gradient
    arc: tuple[str, str, str] = ("#3B9AE1", "#F2A31B", "#7C5CD6")
    brand: tuple[str, str] = ("#0A5F70", "#19B5CC")  # ShiftFlow mark: deep teal -> aqua
    arc_light: tuple[str, str, str] = ("#BFE3FF", "#FFD27A", "#D8CCFF")  # shift colours on the brand tile


@dataclass(frozen=True)
class Role:
    """One button / chip colour role: solid (filled) and soft (tinted) looks plus their hover and pressed shades."""

    solid: str
    hover: str
    pressed: str
    on_solid: str
    soft: str
    soft_border: str
    soft_text: str


# Roles give every kind of action its own colour so the screen can be read at a glance:
# teal = go / main, indigo = look / analyse, amber = redo / change, emerald = finish / export, coral = problem.
_ROLES_LIGHT = {
    "primary": Role("#0B7285", "#095E6E", "#074C59", "#FFFFFF", "#E1F2F5", "#9CCFD8", "#095E6E"),
    "info": Role("#4A42C4", "#3B34A8", "#2F2A8A", "#FFFFFF", "#ECEBFC", "#B8B4EF", "#3B34A8"),
    "success": Role("#13845A", "#0F6C49", "#0B5739", "#FFFFFF", "#E0F4EA", "#9DD5B8", "#0F6C49"),
    "warn": Role("#F2A31B", "#DD9211", "#BF7E0B", "#2B1B00", "#FFF2D4", "#F2CE80", "#7A4A00"),
    "danger": Role("#C23B30", "#A62F26", "#8A241C", "#FFFFFF", "#FCE9E6", "#F0B3AB", "#A62F26"),
}
_ROLES_DARK = {
    "primary": Role("#2DA8BD", "#52C3D6", "#1F8EA2", "#06232A", "#12343D", "#2A6572", "#7ADAE9"),
    "info": Role("#8A84F0", "#A9A4F7", "#6E67DD", "#12103A", "#25234F", "#4A4690", "#B8B4FA"),
    "success": Role("#3DC28D", "#62D6A6", "#2DA675", "#06241A", "#143A2D", "#2B6B52", "#7FE0B5"),
    "warn": Role("#F5B445", "#FFC766", "#D99A2B", "#2B1B00", "#3F3014", "#7A5E22", "#FFD488"),
    "danger": Role("#F0736A", "#FF918A", "#D95A51", "#2D0B08", "#3F1D1A", "#7F3A34", "#FFB1AB"),
}


_LIGHT_CELLS = {
    "S1": ("#C9E2F8", "#0F3C69"), "S2": ("#FFE29B", "#5E4200"), "S3": ("#D9CDF6", "#36227A"),
    "S2A": ("#FFD98A", "#5E4200"), "WO": ("#E3E8EC", "#4B5A68"), "LV": ("#F9CDC1", "#7A2E15"),
    "NA": ("#F0F1F4", "#7A8394"), "XO": ("#F4B183", "#6B2A0A"),
}
_DARK_CELLS = {
    "S1": ("#1F4C7F", "#E1EEFF"), "S2": ("#7A5A0E", "#FFEDB8"), "S3": ("#5B3FA0", "#EFE6FF"),
    "S2A": ("#8A6A12", "#FFEDB8"), "WO": ("#2A3345", "#AEB9CC"), "LV": ("#7A3B2A", "#FFDDD2"),
    "NA": ("#1D2536", "#7F8BA1"), "XO": ("#8B4A22", "#FFE0CC"),
}

LIGHT = Tokens("light", "#E9F0F5", "#FFFFFF", "#F1F6F9", "#C9D7E1", "#14232F", "#51657A", "#0B7285", "#FFFFFF",
               "#0C2434", "#C5D6E2", "#16405A", "#B3261E", "#8A5300", "#12714B", "#D5E0E8", "#EAF0F4", _LIGHT_CELLS,
               accent_hover="#095E6E", title="#0D3347", head="#12384F", head_text="#FFFFFF", sel="#CDE9EE",
               sel_text="#0A3B47", tint="#F3F8FA", bar="#FFFFFF", gold="#F2A31B",
               bg_ok="#E7F5EE", bg_warn="#FFF4DC", bg_err="#FDECEA", bg_info="#E6F1F8", bg2="#DFE9F0")
DARK = Tokens("dark", "#0B1620", "#12222F", "#182C3B", "#28404F", "#E6EEF4", "#9DB2C2", "#2DA8BD", "#06232A",
              "#08121B", "#B6C8D6", "#15364A", "#FF8A80", "#FFC266", "#5FD6A0", "#223645", "#162836", _DARK_CELLS,
              accent_hover="#52C3D6", title="#E6EEF4", head="#183446", head_text="#E6EEF4", sel="#1F4A58",
              sel_text="#FFFFFF", tint="#162836", bar="#12222F", gold="#F5B445",
              bg_ok="#123226", bg_warn="#3A2D12", bg_err="#3A1B19", bg_info="#13303F", bg2="#08111A",
              arc=("#4FA9EE", "#F5B445", "#9A82F0"))

_current = LIGHT


def tokens() -> Tokens:
    return _current


def roles() -> dict[str, Role]:
    return _ROLES_DARK if _current.name == "dark" else _ROLES_LIGHT


def system_prefers_dark() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:
        return False


KPI_TONES = {"teal": "primary", "indigo": "info", "amber": "warn", "coral": "danger", "emerald": "success"}


def _role_qss(t: Tokens) -> str:
    """Button colour roles. Tinted by default; they fill with the solid colour on hover and darken when pressed."""
    rs = _ROLES_DARK if t.name == "dark" else _ROLES_LIGHT
    out = []
    for name, r in rs.items():
        if name == "primary":
            out.append(f"""
QPushButton#primary, QPushButton#primaryBig {{ color: {r.on_solid}; border: 1px solid {r.pressed}; font-weight: 650;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {r.hover if t.name == 'dark' else t.brand[1]}, stop:1 {r.solid}); }}
QPushButton#primary:hover, QPushButton#primaryBig:hover {{ background: {r.hover}; border-color: {r.hover}; }}
QPushButton#primary:pressed, QPushButton#primaryBig:pressed {{ background: {r.pressed}; }}""")
            out.append(f"""
QPushButton#secondary {{ background: {r.soft}; color: {r.soft_text}; border: 1px solid {r.soft_border}; font-weight: 600; }}
QPushButton#secondary:hover {{ background: {r.solid}; color: {r.on_solid}; border-color: {r.solid}; }}
QPushButton#secondary:pressed {{ background: {r.pressed}; color: {r.on_solid}; }}""")
            continue
        solid_mode = name == "success"  # the finishing action is always filled
        if solid_mode:
            out.append(f"""
QPushButton#{name} {{ background: {r.solid}; color: {r.on_solid}; border: 1px solid {r.pressed}; font-weight: 650; }}
QPushButton#{name}:hover {{ background: {r.hover}; border-color: {r.hover}; }}
QPushButton#{name}:pressed {{ background: {r.pressed}; }}""")
        else:
            out.append(f"""
QPushButton#{name} {{ background: {r.soft}; color: {r.soft_text}; border: 1px solid {r.soft_border}; font-weight: 600; }}
QPushButton#{name}:hover {{ background: {r.solid}; color: {r.on_solid}; border-color: {r.solid}; }}
QPushButton#{name}:pressed {{ background: {r.pressed}; color: {r.on_solid}; }}""")
        out.append(f"QPushButton#{name}:focus {{ border: 2px solid {r.solid}; }}")
    out.append(f"QPushButton#primary:focus, QPushButton#secondary:focus {{ border: 2px solid {t.gold}; }}")
    out.append(f"""
QPushButton#primary:disabled, QPushButton#secondary:disabled, QPushButton#info:disabled, QPushButton#success:disabled,
QPushButton#warn:disabled, QPushButton#danger:disabled, QPushButton#primaryBig:disabled {{
    background: {t.surface2}; color: {t.muted}; border: 1px solid {t.border}; font-weight: 500; }}""")
    for tone, role in KPI_TONES.items():
        out.append(f'QFrame#kpi[tone="{tone}"] {{ border-left: 5px solid {rs[role].solid}; }}')
        out.append(f'QFrame#kpi[tone="{tone}"][drill="true"]:hover {{ background: {rs[role].soft}; border-color: {rs[role].solid}; }}')
    return "\n".join(out)


def qss(t: Tokens) -> str:
    return f"""
* {{ font-family: "Segoe UI Variable", "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; font-size: 13px; }}
QMainWindow, QDialog {{ background: {t.bg}; color: {t.text}; }}
QWidget#page {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t.bg}, stop:1 {t.bg2}); color: {t.text}; }}
QWidget {{ color: {t.text}; }}
QLabel {{ background: transparent; }}
QToolTip {{ background: {t.nav}; color: #FFFFFF; border: 1px solid {t.nav_active}; padding: 6px 8px; border-radius: 4px; }}
QFrame#card, QFrame#panel {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 10px; }}
QFrame#kpi {{ background: {t.surface}; border: 1px solid {t.border}; border-left: 5px solid {t.accent}; border-radius: 10px; }}
QLabel#kpiValue {{ font-size: 23px; font-weight: 700; color: {t.title}; }}
QLabel#kpiLabel {{ color: {t.muted}; font-size: 11px; font-weight: 600; }}
QLabel#h1 {{ font-size: 22px; font-weight: 700; color: {t.title}; }}
QLabel#h2 {{ font-size: 15px; font-weight: 650; color: {t.title}; }}
QLabel#muted {{ color: {t.muted}; }}
QFrame#topbar {{ background: {t.bar}; border-bottom: 1px solid {t.border}; }}
QFrame#arcLine {{ border: none; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 {t.arc[0]}, stop:0.5 {t.arc[1]}, stop:1 {t.arc[2]}); }}
QFrame#sidebar {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t.brand[0]}, stop:0.16 {t.nav_active}, stop:0.34 {t.nav}, stop:1 {t.nav}); }}
QFrame#sideRule {{ background: {t.nav_active}; max-height: 1px; min-height: 1px; border: none; }}
QLabel#brand {{ color: #FFFFFF; font-size: 19px; font-weight: 700; letter-spacing: 0.2px; }}
QLabel#tagline {{ color: {t.nav_text}; font-size: 11px; }}
QLabel#sideNote {{ color: {t.nav_text}; font-size: 11px; }}
QPushButton#nav {{ background: transparent; color: {t.nav_text}; text-align: left; padding: 10px 14px; border: none;
    border-left: 4px solid transparent; border-radius: 8px; font-size: 13px; }}
QPushButton#nav:hover {{ background: {t.nav_active}; color: #FFFFFF; }}
QPushButton#nav:pressed {{ background: {t.nav}; }}
QPushButton#nav:checked {{ background: {t.nav_active}; color: #FFFFFF; font-weight: 650; border-left: 4px solid {t.gold}; }}
QPushButton#nav:focus {{ border: 2px solid {t.gold}; }}
QPushButton {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 7px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {t.accent}; background: {t.sel}; color: {t.sel_text}; }}
QPushButton:pressed {{ background: {t.border}; }}
QPushButton:focus {{ border: 2px solid {t.accent}; }}
QPushButton:disabled {{ color: {t.muted}; background: {t.bg}; border-color: {t.border}; }}
QPushButton::menu-indicator {{ subcontrol-position: right center; subcontrol-origin: padding; right: 6px; }}
QPushButton#primaryBig {{ border-radius: 16px; font-size: 24px; font-weight: 700; padding: 28px 56px; }}
QPushButton#icon {{ padding: 6px 9px; }}
{_role_qss(t)}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit, QPlainTextEdit, QTextEdit {{
    background: {t.surface}; border: 1px solid {t.border}; border-radius: 6px; padding: 5px 8px;
    selection-background-color: {t.sel}; selection-color: {t.sel_text}; }}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {t.accent}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {{ border: 2px solid {t.accent}; }}
QComboBox QAbstractItemView {{ background: {t.surface}; color: {t.text}; selection-background-color: {t.sel};
    selection-color: {t.sel_text}; border: 1px solid {t.border}; }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {t.muted}; border-radius: 4px; background: {t.surface}; }}
QCheckBox::indicator:hover {{ border-color: {t.accent}; }}
QCheckBox::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; }}
QCheckBox:focus {{ color: {t.accent}; }}
QTableView, QTableWidget, QTreeWidget, QListWidget {{ background: {t.surface}; alternate-background-color: {t.tint};
    gridline-color: {t.grid}; border: 1px solid {t.border}; border-radius: 8px;
    selection-background-color: {t.sel}; selection-color: {t.sel_text}; }}
QHeaderView::section {{ background: {t.head}; color: {t.head_text}; padding: 6px 6px; border: none;
    border-right: 1px solid {t.nav_active}; border-bottom: 2px solid {t.accent}; font-weight: 600; }}
QTableCornerButton::section {{ background: {t.head}; border: none; }}
QListWidget::item:hover, QTreeWidget::item:hover {{ background: {t.sel}; color: {t.sel_text}; }}
QHeaderView::section:hover {{ background: {t.nav_active}; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar::handle {{ background: {t.border}; border-radius: 5px; min-width: 24px; min-height: 24px; margin: 1px; }}
QScrollBar::handle:hover {{ background: {t.accent}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QProgressBar {{ border: 1px solid {t.border}; border-radius: 6px; background: {t.surface2}; text-align: center; height: 14px; }}
QProgressBar::chunk {{ border-radius: 5px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
    stop:0 {t.arc[0]}, stop:0.5 {t.arc[1]}, stop:1 {t.arc[2]}); }}
QFrame#bannerError {{ background: {t.bg_err}; border: 1px solid {t.danger}; border-left: 5px solid {t.danger}; border-radius: 8px; }}
QFrame#bannerWarn {{ background: {t.bg_warn}; border: 1px solid {t.warn}; border-left: 5px solid {t.warn}; border-radius: 8px; }}
QFrame#bannerOk {{ background: {t.bg_ok}; border: 1px solid {t.ok}; border-left: 5px solid {t.ok}; border-radius: 8px; }}
QFrame#bannerInfo {{ background: {t.bg_info}; border: 1px solid {t.accent}; border-left: 5px solid {t.accent}; border-radius: 8px; }}
QTabWidget::pane {{ border: 1px solid {t.border}; border-radius: 8px; background: {t.surface}; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: {t.surface2}; color: {t.muted}; padding: 7px 14px; border: 1px solid {t.border}; border-bottom: none;
    border-top-left-radius: 7px; border-top-right-radius: 7px; margin-right: 2px; }}
QTabBar::tab:hover {{ background: {t.sel}; color: {t.sel_text}; }}
QTabBar::tab:selected {{ background: {t.surface}; font-weight: 650; color: {t.accent}; border-top: 3px solid {t.accent}; }}
QGroupBox {{ border: 1px solid {t.border}; border-radius: 8px; margin-top: 14px; padding: 12px 10px 8px 10px; background: {t.surface}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {t.accent}; font-weight: 650; }}
QMenu {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 8px; padding: 5px; }}
QMenu::item {{ padding: 7px 26px 7px 14px; border-radius: 5px; }}
QMenu::item:selected {{ background: {t.sel}; color: {t.sel_text}; }}
QMenu::item:disabled {{ color: {t.muted}; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: 5px 8px; }}
QStatusBar {{ background: {t.surface}; color: {t.muted}; border-top: 1px solid {t.border}; }}
QSplitter::handle {{ background: {t.border}; }}
QFrame#assistant {{ background: {t.surface}; border-left: 1px solid {t.border}; }}
QTextBrowser {{ background: {t.surface}; border: 1px solid {t.border}; border-radius: 8px; }}
QLabel#legendChip {{ border-radius: 9px; padding: 2px 10px; font-weight: 600; font-size: 12px; }}
"""


class _HandCursor(QObject):
    """Buttons, combo boxes and tabs show a pointing hand on hover, so clickable things look clickable."""

    def eventFilter(self, obj, ev):  # noqa: N802 - Qt API
        if ev.type() == QEvent.Type.Show and isinstance(obj, (QPushButton, QComboBox, QTabBar, QCheckBox)):
            if obj.cursor().shape() == Qt.CursorShape.ArrowCursor:
                obj.setCursor(Qt.CursorShape.PointingHandCursor)
        return False


_hand: _HandCursor | None = None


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
    global _hand
    if _hand is None:
        _hand = _HandCursor(app)
        app.installEventFilter(_hand)
    app.setStyle("Fusion")
    app.setPalette(pal)
    app.setStyleSheet(qss(t))
    return t
