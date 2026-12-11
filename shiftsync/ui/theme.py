"""Design tokens, QSS and theme switching (light/dark). Theme lives only in memory (or follows the OS)."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QPushButton, QTabBar

from .. import brand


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
# canopy green = go / main, lake blue = look / analyse, sun = redo / change, leaf = finish / export, clay = problem.
_ROLES_LIGHT = {
    "primary": Role("#1E6B47", "#14432F", "#0F3422", "#FFFFFF", "#E2F0E5", "#A9CFB3", "#14432F"),
    "info": Role("#2F6F95", "#255C7C", "#1C4963", "#FFFFFF", "#E3EEF5", "#A9C7DA", "#255C7C"),
    "success": Role("#3F8F45", "#337A39", "#28632E", "#FFFFFF", "#E4F2E2", "#ADD3A9", "#2C6A31"),
    "warn": Role("#E3A93A", "#CF962A", "#B5801F", "#2B1B00", "#FCF0D2", "#EDCB85", "#6E4A00"),
    "danger": Role("#B4472F", "#983B27", "#7E301F", "#FFFFFF", "#FBE7E1", "#EBB3A4", "#983B27"),
}
_ROLES_DARK = {
    "primary": Role("#4CB97A", "#6FD097", "#3A9D63", "#06200F", "#163A27", "#2C6B48", "#8FE0B0"),
    "info": Role("#6FB0D6", "#8FC4E3", "#5797BD", "#0A1E2A", "#16303F", "#2D5A75", "#A8D3EC"),
    "success": Role("#7CC870", "#98D88E", "#64AE59", "#0C220A", "#1C3A18", "#3A6E33", "#A9E39F"),
    "warn": Role("#F2C46A", "#FFD488", "#D9A94E", "#2B1B00", "#3F3214", "#7A6124", "#FFDA97"),
    "danger": Role("#F08A74", "#FFA592", "#D7705B", "#2D0E08", "#3F1F18", "#7F3F31", "#FFB9A9"),
}


# Shift cells: S1 river (day), S2 sun (evening), S3 dusk (night) - the same colours as the web edition and the logo band.
_LIGHT_CELLS = {
    "S1": ("#D4E8F3", "#134563"), "S2": ("#FBE6B5", "#5A3D00"), "S3": ("#E0DDF4", "#2E2970"),
    "S2A": ("#F8DB9A", "#5A3D00"), "WO": ("#E5EAE3", "#4E5D52"), "LV": ("#F4D3C6", "#7A2E15"),
    "NA": ("#F1F3EF", "#7C877F"), "XO": ("#F2B9A0", "#6B2A0A"),
}
_DARK_CELLS = {
    "S1": ("#1E4A63", "#DDEEF8"), "S2": ("#6E5212", "#FFEDC0"), "S3": ("#3F3A7A", "#ECE9FF"),
    "S2A": ("#7D5F16", "#FFEDC0"), "WO": ("#22322A", "#A9BBAE"), "LV": ("#6E3524", "#FFDCCF"),
    "NA": ("#18241E", "#7E9184"), "XO": ("#7E4422", "#FFE0CC"),
}

# "Canopy" theme: forest navigation, sage page, canopy-green actions (see shiftsync/brand.py for the shared palette).
LIGHT = Tokens("light", "#EEF3EC", "#FFFFFF", "#F5F8F3", "#CFDCCB", "#142219", "#56685C", "#1E6B47", "#FFFFFF",
               "#14432F", "#CFE3D4", "#215A40", "#B4472F", "#7A5200", "#1C6B3E", "#DCE5D8", "#EDF2EA", _LIGHT_CELLS,
               accent_hover="#14432F", title="#123826", head="#1D4A37", head_text="#FFFFFF", sel="#D3EAD6",
               sel_text="#10351F", tint="#F4F8F2", bar="#FFFFFF", gold="#E3A93A",
               bg_ok="#E2F1E4", bg_warn="#FCF1D2", bg_err="#FBE6E0", bg_info="#E3F0F5", bg2="#E2EBDF",
               arc=(brand.RIVER, brand.SUN, brand.DUSK), brand=brand.TILE, arc_light=brand.LEAVES)
DARK = Tokens("dark", "#0D1913", "#13241B", "#192F23", "#2A4536", "#E4EFE7", "#9DB5A5", "#4CB97A", "#06200F",
              "#09140E", "#B6CDBD", "#173A29", "#FF8C78", "#F2C46A", "#6BD49A", "#23392C", "#16281E", _DARK_CELLS,
              accent_hover="#6FD097", title="#E4EFE7", head="#1B3829", head_text="#E4EFE7", sel="#1F4A33",
              sel_text="#FFFFFF", tint="#16281E", bar="#13241B", gold="#F2C46A",
              bg_ok="#12321F", bg_warn="#3A2F12", bg_err="#3A1D17", bg_info="#13303A", bg2="#08120C",
              arc=("#5FA9D0", "#F2C46A", "#9A92E0"), brand=brand.TILE, arc_light=brand.LEAVES)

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
