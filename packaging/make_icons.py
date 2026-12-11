"""Render the ShiftFlow leaf-cycle mark to packaging/shiftflow.png (256 px) and shiftflow.ico (16-256 px).

    QT_QPA_PLATFORM=offscreen python packaging/make_icons.py

Uses the same drawing code as the app window (shiftsync.ui.icons.draw_logo), so the installer icon always matches.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QPainter  # noqa: E402

from shiftsync.ui.icons import draw_logo  # noqa: E402


def render(size: int, dest: Path) -> None:
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw_logo(p, QRectF(0, 0, size, size))
    p.end()
    img.save(str(dest))


if __name__ == "__main__":
    app = QGuiApplication(sys.argv)
    png = ROOT / "packaging" / "shiftflow.png"
    render(256, png)
    Image.open(png).save(ROOT / "packaging" / "shiftflow.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", png, ROOT / "packaging" / "shiftflow.ico")
