"""python -m shiftsync  - launches the offline desktop application."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from . import APP_NAME
    from .ui.main_window import MainWindow

    args = list(sys.argv if argv is None else argv)
    app = QApplication(args)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    mode = "system"
    if "--dark" in args:
        mode = "dark"
    elif "--light" in args:
        mode = "light"
    win = MainWindow(app, mode)
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
