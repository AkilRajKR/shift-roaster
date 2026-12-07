# PyInstaller spec for ShiftSync 2.0. Build on the TARGET OS (PyInstaller does not cross-compile):
#   pip install pyinstaller
#   pyinstaller packaging/shiftsync.spec --noconfirm
# Output: dist/ShiftSync/ (one-folder build, recommended for PySide6 + OR-Tools).
# NOTE: not built or tested for Windows in the development environment; do a smoke test on a clean Windows machine.
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas, binaries, hiddenimports = [], [], collect_submodules("shiftsync")
for pkg in ("ortools", "tzdata", "openpyxl", "defusedxml"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h

a = Analysis(["../shiftsync/__main__.py"], pathex=[".."], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtQml", "PySide6.Qt3DCore"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ShiftSync", console=False)
coll = COLLECT(exe, a.binaries, a.datas, name="ShiftSync")
