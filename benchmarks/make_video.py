"""Render a captioned walkthrough video of the real app (offscreen Qt frames + ffmpeg). No audio.

Usage: QT_QPA_PLATFORM=offscreen python benchmarks/make_video.py out.mp4
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtWidgets import QAbstractItemView, QApplication

from shiftsync.domain.policies import FridayMode, SchedulingPolicy, WeekendPolicy
from shiftsync.excel.reader import default_options, import_workbook, inspect_workbook
from shiftsync.excel.template import write_template
from shiftsync.services.generate import generate_roster
from shiftsync.ui.main_window import MainWindow

W, H, FPS = 1920, 1080, 10
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
frames: list[Image.Image] = []


def font(sz: int, bold=False):
    try:
        return ImageFont.truetype(BOLD if bold else FONT, sz)
    except OSError:
        return ImageFont.load_default()


def wrap(d, text, f, width):
    out, line = [], ""
    for word in text.split():
        t = (line + " " + word).strip()
        if d.textlength(t, font=f) <= width:
            line = t
        else:
            out.append(line)
            line = word
    return out + [line]


def card(title: str, lines: list[str], seconds: float, bg=(18, 24, 38)) -> None:
    im = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(im)
    d.text((120, 200), title, font=font(78, True), fill=(255, 255, 255))
    y = 350
    for ln in lines:
        for sub in wrap(d, ln, font(40), W - 240):
            d.text((120, y), sub, font=font(40), fill=(200, 210, 230))
            y += 58
        y += 14
    frames.extend([im] * int(seconds * FPS))


def shot(w, app, caption: str, seconds: float, step: str) -> Image.Image:
    app.processEvents()
    pm = w.grab()
    tmp = Path(tempfile.gettempdir()) / "ss_frame.png"
    pm.save(str(tmp))
    shot_im = Image.open(tmp).convert("RGB")
    return compose(shot_im, caption, step)


def compose(shot_im: Image.Image, caption: str, step: str) -> Image.Image:
    im = Image.new("RGB", (W, H), (12, 16, 26))
    area_h = H - 190
    r = min(W / shot_im.width, area_h / shot_im.height)
    s = shot_im.resize((int(shot_im.width * r), int(shot_im.height * r)), Image.LANCZOS)
    im.paste(s, ((W - s.width) // 2, 10))
    d = ImageDraw.Draw(im)
    d.rectangle([0, H - 170, W, H], fill=(20, 28, 46))
    d.text((60, H - 160), step, font=font(26, True), fill=(120, 170, 255))
    y = H - 120
    for ln in wrap(d, caption, font(34), W - 120)[:3]:
        d.text((60, y), ln, font=font(34), fill=(255, 255, 255))
        y += 44
    return im


def hold(im: Image.Image, seconds: float) -> None:
    frames.extend([im] * int(seconds * FPS))


def main(out: str) -> None:
    app = QApplication([])
    tmp = Path(tempfile.mkdtemp())
    w = MainWindow(app, "light")
    w.resize(1500, 860)
    w.show()

    card("ShiftSync 2.0", [
        "Offline monthly workforce scheduler for rotating S1 / S2 / S3 shifts.",
        "Excel in, validated Excel roster out. No AI, no network, no database, no login.",
        "This video is a scripted run of the real application on synthetic data.",
    ], 6)

    w.goto(1)
    hold(shot(w, app, "Start on the Import page. Drop in an Excel workbook, or download the template, which contains example employees.", 0, "STEP 1 - IMPORT"), 5)

    src = write_template(tmp / "employees.xlsx")
    insp = inspect_workbook(src)
    opts = default_options(insp)
    res = import_workbook(src, opts)
    w.session.load_import(src, insp, opts, res)
    w.session.set_month(2026, 12)
    w.refresh_all()
    w.goto(1)
    hold(shot(w, app, f"The file is safety-checked (no macros, links or formulas) and parsed. {len(res.employees)} employees loaded; any bad rows are listed with sheet and row number and can be exported.", 0, "STEP 1 - IMPORT"), 7)

    pol = SchedulingPolicy(weekend_policy=WeekendPolicy.STRICT_CALENDAR, friday_mode=FridayMode.ALTERNATE)
    w.session.set_policy(pol)
    w.p_settings.load_policy(pol)
    w.goto(4)
    hold(shot(w, app, "Settings: pick the month and the weekend policy. A Friday S2 shift ends at 00:30 Saturday, so the app never guesses: you must choose strict calendar (with an alternate S2A ending 23:45) or roster-date.", 0, "STEP 2 - CHOOSE POLICY"), 8)

    r = generate_roster(w.session.build_request())
    w.session.attach_result(r)
    w.refresh_all()
    w.goto(0)
    hold(shot(w, app, f"Generate runs in a background worker so the window never freezes. Result: {r.status}, {r.report.summary()}. Round robin is used for simple pools, OR-Tools CP-SAT for constrained ones.", 0, "STEP 3 - GENERATE"), 8)

    w.goto(2)
    app.processEvents()
    base = shot(w, app, "Roster: one row per person, one column per day. Each cell shows a glyph and a text code (S1, S2, S3, S2A, WO, LV, NA, XO), never colour alone. Search and filter by team, location or shift.", 0, "STEP 4 - REVIEW ROSTER")
    hold(base, 6)
    views = [v for v in w.pages[2].findChildren(QAbstractItemView) if v.horizontalScrollBar().maximum() > 0]
    if views:
        v = views[-1]
        mx = v.horizontalScrollBar().maximum()
        for i in range(30):
            v.horizontalScrollBar().setValue(int(mx * i / 29))
            hold(shot(w, app, "Each person keeps one shift per Monday-week, and the rotation moves S1 to S2 to S3 from week to week.", 0, "STEP 4 - REVIEW ROSTER"), 0.2)
        v.horizontalScrollBar().setValue(0)

    w.goto(3)
    app.processEvents()
    w.pages[3].refresh()
    hold(shot(w, app, "Coverage and rotation: weekly head-count per shift, with further tabs for daily coverage, soft target gaps, rotation exceptions and validation results.", 0, "STEP 5 - COVERAGE & FAIRNESS"), 8)

    w.apply_theme("dark")
    w.goto(2)
    hold(shot(w, app, "Light and dark themes. The independent validator re-derives every rule from the cells; hard errors block export.", 0, "STEP 6 - DARK THEME & VALIDATION"), 6)
    w.goto(0)
    hold(shot(w, app, "Export writes a 10-sheet workbook, re-opens it and re-validates it before saving. Open that file as next month's input and the rotation continues.", 0, "STEP 7 - EXPORT & CARRY FORWARD"), 7)

    card("What was built", [
        "Python 3.12+ and PySide6 desktop app, run with: python -m shiftsync",
        "Deterministic round robin plus local OR-Tools CP-SAT; plain-language infeasibility reasons.",
        "134 automated tests; 1,000 employees import-to-export in about 9 seconds.",
        "Known limits: no Windows build yet, rest rules are organisational settings, export is the full roster.",
    ], 9)

    d = Path(tempfile.mkdtemp())
    for i, f in enumerate(frames):
        f.save(d / f"f{i:05d}.png")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(FPS), "-i", str(d / "f%05d.png"),
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23", out], check=True)
    shutil.rmtree(d)
    print("wrote", out, len(frames) / FPS, "seconds")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "docs/video/ShiftSync_Walkthrough.mp4")
