from __future__ import annotations

import pytest
from PySide6.QtWidgets import QMessageBox

from shiftsync.excel.template import write_template


@pytest.fixture
def win(qtbot, monkeypatch):
    # dialogs must never block a headless test run
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    from shiftsync.ui.main_window import MainWindow
    w = MainWindow(None, "light")
    qtbot.addWidget(w)
    w.errors = []
    w.error = lambda title, text: w.errors.append((title, text))
    w.confirm = lambda *a, **k: True
    w.show()
    yield w
    w.session.unsaved = False  # never block teardown with the unsaved-roster prompt
    w.close()


@pytest.fixture
def template(tmp_path):
    return write_template(tmp_path / "template.xlsx")
