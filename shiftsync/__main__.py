"""python -m shiftsync  - launches the offline desktop application."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv if argv is None else argv)
    if "--self-test" in args:  # headless check of an install or a packaged build; no window, no network
        from .services.selftest import run

        return run()

    from PySide6.QtWidgets import QApplication

    from . import APP_NAME
    from .ui.main_window import MainWindow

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
