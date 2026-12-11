# PyInstaller spec for ShiftFlow. Build on the TARGET OS (PyInstaller does not cross-compile):
#   pip install pyinstaller
#   pyinstaller packaging/shiftflow.spec --noconfirm
# Output: dist/ShiftFlow/ (one-folder build, recommended for PySide6 + OR-Tools).
# Check the result with:  dist/ShiftFlow/ShiftFlow --self-test   (exit code 0 = every step passed)
# Verified on Linux for 3.5.1; not built on Windows in the development environment - run the self-test there once.
import os
import sys

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = os.path.abspath(os.path.join(SPECPATH, ".."))  # the project folder, wherever pyinstaller is run from
sys.path.insert(0, ROOT)  # find the shiftsync package from source (an editable install is not followed by PyInstaller)

datas, binaries, hiddenimports = [], [], collect_submodules("shiftsync")
for pkg in ("ortools", "tzdata", "openpyxl", "defusedxml"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h

a = Analysis([os.path.join(SPECPATH, "launcher.py")], pathex=[ROOT], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtQml", "PySide6.Qt3DCore"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ShiftFlow", console=False, icon=os.path.join(SPECPATH, "shiftflow.ico"))
coll = COLLECT(exe, a.binaries, a.datas, name="ShiftFlow")
