"""Every button and menu item the user can see is wired to something, and clicking it never crashes.

The test walks each screen in each application state (nothing loaded, workbook imported, roster generated),
clicks every visible, enabled button and every menu item, and closes whatever window or dialog it opened.
Modal dialogs are answered "cancel" so nothing is written to disk.
"""
from __future__ import annotations

from PySide6.QtCore import QMetaMethod
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QCalendarWidget,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTabBar,
    QTabWidget,
    QToolButton,
    QWidget,
)
from shiboken6 import isValid

from tests.gui.test_gui import load, set_policy

SIGNALS = ("clicked", "toggled", "pressed", "released", "triggered")


def _wired(obj) -> bool:
    grp = obj.group() if isinstance(obj, QAbstractButton) else None
    if grp is not None and any(grp.isSignalConnected(QMetaMethod.fromSignal(getattr(grp, n)))
                               for n in ("idClicked", "buttonClicked", "idToggled", "buttonToggled")):
        return True  # e.g. the sidebar: one QButtonGroup drives the page switch
    for name in SIGNALS:
        sig = getattr(obj, name, None)
        if sig is not None and obj.isSignalConnected(QMetaMethod.fromSignal(sig)):
            return True
    return False


def _internal(b: QAbstractButton) -> bool:
    """Qt's own sub-buttons (tab scroll arrows, line-edit clear buttons, calendar arrows, dialog boxes)."""
    if b.objectName().startswith("qt_"):
        return True
    p = b.parentWidget()
    while p is not None:
        if isinstance(p, (QTabBar, QLineEdit, QCalendarWidget, QDialogButtonBox)):
            return True
        p = p.parentWidget()
    return False


def _user_buttons(root: QWidget) -> list[QAbstractButton]:
    return [b for b in root.findChildren(QAbstractButton)
            if isinstance(b, (QPushButton, QToolButton)) and b.isVisible() and not _internal(b)]


def _label(b) -> str:
    return (b.text() or b.toolTip() or b.accessibleName() or b.objectName() or type(b).__name__).replace("&", "")


OPENED: list[str] = []


def _close_popups(win, qtbot=None) -> None:
    """Close windows a click opened; first click every wired button inside them (one level deep)."""
    for w in QApplication.topLevelWidgets():
        if w is win or not w.isVisible() or isinstance(w, QMenu):
            continue
        if qtbot is not None:
            for b in _user_buttons(w):
                if b.isVisible() and b.isEnabled() and _wired(b) and b.menu() is None:
                    b.click()
                    qtbot.waitUntil(lambda: not win.busy, timeout=120000)
                    OPENED.append(f"{w.windowTitle()} / {_label(b)}")
        w.close()
    QApplication.processEvents()


def _quiet_dialogs(monkeypatch) -> None:
    yes = QMessageBox.StandardButton.Cancel
    for name in ("question", "information", "warning", "critical"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: yes))
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Cancel)
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)  # every custom dialog is cancelled
    monkeypatch.setattr(QMenu, "exec", lambda self, *a, **k: None)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: ("", "")))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: ("", "")))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: ""))
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("", False)))
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *a, **k: ("", False)))


def _click_inside(win, qtbot, root: QWidget, label: str, clicked: list[str], unwired: list[str]) -> None:
    """Click the wired buttons of one area (a tab or a side panel) that the main sweep cannot see yet."""
    buttons = sorted(_user_buttons(root), key=lambda b: _label(b) == "Close")  # closing the area goes last
    for b in buttons:
        if not isValid(b):
            continue  # a reply replaced its action buttons; the new ones are checked by the assistant tests
        if not b.isVisible():
            continue
        if not _wired(b) and b.menu() is None:
            unwired.append(f"{label} / {_label(b)}")
            continue
        if not b.isEnabled():
            clicked.append(f"{label} / {_label(b)} (wired; greyed out until there is something to act on)")
            continue
        if b.menu() is None:
            b.click()
            qtbot.waitUntil(lambda: not win.busy, timeout=120000)
            _close_popups(win, qtbot)
            clicked.append(f"{label} / {_label(b)}")


def _sweep_tabs_and_panels(win, qtbot, state: str) -> list[str]:
    clicked: list[str] = []
    unwired: list[str] = []
    for page in range(win.stack.count()):
        win.goto(page)
        QApplication.processEvents()
        for tw in win.stack.currentWidget().findChildren(QTabWidget):
            if not tw.isVisible():
                continue
            for i in range(tw.count()):
                tw.setCurrentIndex(i)
                QApplication.processEvents()
                _click_inside(win, qtbot, tw.widget(i), f"{state} / page {page} / tab {tw.tabText(i)}", clicked, unwired)
    if not win.assistant.isVisible():
        win.toggle_assistant()
    QApplication.processEvents()
    _click_inside(win, qtbot, win.assistant, f"{state} / assistant", clicked, unwired)
    if win.assistant.isVisible():
        win.toggle_assistant()
    assert not unwired, "Buttons with nothing connected: " + "; ".join(unwired)
    return clicked


def _sweep(win, qtbot, state: str) -> list[str]:
    """Click everything on every screen; return the labels clicked. Fails on an unwired control or an exception."""
    clicked: list[str] = []
    unwired: list[str] = []
    for page in range(win.stack.count()):
        win.goto(page)
        QApplication.processEvents()
        for b in _user_buttons(win):
            if not (b.isVisible() and b.isEnabled()):
                continue  # an earlier click may have changed the state (e.g. Undo emptied the stack)
            label = f"{state} / page {page} / {_label(b)}"
            menu = b.menu()
            if not _wired(b) and menu is None:
                unwired.append(label)
                continue
            if menu is not None:
                for act in menu.actions():
                    if act.isSeparator() or act.menu() is not None or not act.isEnabled() or not act.isVisible():
                        continue
                    if not _wired(act):
                        unwired.append(f"{label} > {act.text()}")
                        continue
                    act.trigger()
                    qtbot.waitUntil(lambda: not win.busy, timeout=120000)
                    _close_popups(win, qtbot)
                    clicked.append(f"{label} > {act.text()}")
                    win.goto(page)
            else:
                b.click()
                qtbot.waitUntil(lambda: not win.busy, timeout=120000)
                _close_popups(win, qtbot)
                clicked.append(label)
                win.goto(page)
    assert not unwired, "Buttons or menu items with nothing connected: " + "; ".join(unwired)
    return clicked


def test_every_button_and_menu_item_works_in_every_state(win, qtbot, template, monkeypatch):
    _quiet_dialogs(monkeypatch)
    win.errors.clear()
    empty = _sweep(win, qtbot, "empty")
    assert any("Choose workbook" in c for c in empty)

    load(win, qtbot, template)
    win.session.set_month(2026, 12)
    set_policy(win)
    imported = _sweep(win, qtbot, "imported")
    assert imported

    win.generate()
    qtbot.waitUntil(lambda: not win.busy and win.session.roster is not None, timeout=120000)
    done = _sweep_tabs_and_panels(win, qtbot, "generated")  # first, while the dashboard shows this roster
    done += _sweep(win, qtbot, "generated")
    assert any("assistant / Clear chat" in c for c in done)
    assert any("Export" in c for c in done) and any("Monthly Report" in c for c in done)

    # nothing above may have produced an internal error, and the roster must still be there and valid
    assert not [e for e in win.errors if "Unexpected" in e[0] or "internal" in e[1].lower()], win.errors
    assert win.session.roster is not None and win.session.result.report.ok
    print(f"\nclicked {len(empty) + len(imported) + len(done)} controls on the main window, "
          f"{len(OPENED)} inside the windows they opened")
    for c in empty + imported + done + OPENED:
        print("  ", c)
