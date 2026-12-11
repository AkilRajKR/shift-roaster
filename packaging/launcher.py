"""Entry script for the PyInstaller build.

PyInstaller runs its entry script as a top-level module, so shiftsync/__main__.py (which uses package-relative
imports) cannot be the entry script itself. This file imports the package normally and starts the same main().
"""
from shiftsync.__main__ import main

raise SystemExit(main())
