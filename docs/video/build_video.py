"""Builds docs/video/ShiftFlow_Walkthrough.mp4: a SILENT screen walkthrough with on-screen captions (v3.4).

Everything on screen is the REAL application, driven offscreen with the sample workbook template; nothing is mocked up.
There is no audio. Each scene is held long enough to read its caption (about 0.4 s a word), captions are burnt in, and
a .srt plus CAPTIONS.txt are written.

Needs: PySide6, Pillow and ffmpeg on the PATH.   Run from the repository root:
    QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.2 python docs/video/build_video.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "1.2")
os.environ["SHIFTSYNC_HOME"] = tempfile.mkdtemp(prefix="shiftflow_video_home_")  # never touch the real saved rosters

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = Path(__file__).resolve().parent
WORK = Path(tempfile.mkdtemp(prefix="sf_"))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from shiftsync import APP_NAME, APP_TAGLINE  # noqa: E402
from shiftsync.excel.template import write_template  # noqa: E402
from shiftsync.ui import icons  # noqa: E402
from shiftsync.ui.main_window import MainWindow  # noqa: E402
from shiftsync.ui.widgets import agent_dialogs  # noqa: E402

W, H = 1920, 1080
APP_H = H - 122  # picture area above the caption strip: 1600x798 logical pixels at 1.2x
FONT = "/usr/share/fonts/opentype/inter/Inter-Medium.otf"
FONT_BOLD = "/usr/share/fonts/opentype/inter/Inter-Bold.otf"


def pump(cond, timeout=180):
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.02)


def settle(n=14):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.03)


def grab(widget, name) -> Path:
    settle()
    p = WORK / f"{name}.png"
    widget.grab().save(str(p))
    return p


def over_dialog(base: Path, dlg, name: str) -> Path:
    """The dialog centred over the dimmed application window."""
    dlg.show()
    settle()
    dp = WORK / f"{name}_dlg.png"
    dlg.grab().save(str(dp))
    dlg.hide()
    img = Image.open(base).convert("RGB")
    shade = Image.new("RGB", img.size, (10, 25, 38))
    img = Image.blend(img, shade, 0.45)
    d = Image.open(dp).convert("RGB")
    x, y = (img.width - d.width) // 2, max(20, (img.height - d.height) // 2 - 40)
    sh = Image.new("RGBA", (d.width + 40, d.height + 40), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((10, 10, d.width + 30, d.height + 30), 14, fill=(0, 0, 0, 90))
    img.paste(sh, (x - 20, y - 14), sh)
    img.paste(d, (x, y))
    out = WORK / f"{name}.png"
    img.save(out)
    return out


def card(title: str, sub: str, name: str) -> Path:
    """Title / closing card: the logo, the name and the tagline."""
    img = Image.new("RGB", (W, H), (10, 38, 52))
    px = ImageDraw.Draw(img)
    for y in range(H):  # soft vertical gradient in the brand teal
        k = y / H
        px.line((0, y, W, y), fill=(int(10 + 8 * k), int(38 + 60 * k), int(52 + 70 * k)))
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    q = QImage(420, 420, QImage.Format.Format_ARGB32)
    q.fill(Qt.GlobalColor.transparent)
    p = QPainter(q)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    icons.draw_logo(p, QRectF(0, 0, 420, 420))
    p.end()
    lp = WORK / "logo.png"
    q.save(str(lp))
    logo = Image.open(lp).convert("RGBA").resize((300, 300))
    img.paste(logo, (W // 2 - 150, 250), logo)
    d = ImageDraw.Draw(img)
    f1, f2 = ImageFont.truetype(FONT_BOLD, 96), ImageFont.truetype(FONT, 40)
    d.text((W // 2, 640), title, font=f1, fill=(255, 255, 255), anchor="mm")
    d.text((W // 2, 730), sub, font=f2, fill=(197, 214, 226), anchor="mm")
    arc = [(59, 154, 225), (242, 163, 27), (124, 92, 214)]  # the shift arc: S1, S2, S3
    for i, c in enumerate(arc):
        d.rounded_rectangle((W // 2 - 240 + i * 160, 800, W // 2 - 100 + i * 160, 808), 4, fill=c)
    out = WORK / f"{name}.png"
    img.save(out)
    return out


def captioned(src: Path, text: str, name: str) -> Path:
    """Application picture on top, caption strip below it (cards keep their full frame and get the strip over their empty foot)."""
    pic = Image.open(src).convert("RGB")
    img = Image.new("RGB", (W, H), (8, 26, 38))
    if pic.height == H:  # title / closing card
        img.paste(pic.resize((W, H), Image.LANCZOS))
    else:
        k = min(W / pic.width, APP_H / pic.height)  # fit, never stretch
        fit = pic.resize((int(pic.width * k), int(pic.height * k)), Image.LANCZOS)
        img.paste(fit, ((W - fit.width) // 2, (APP_H - fit.height) // 2))
    d = ImageDraw.Draw(img, "RGBA")
    for size in (34, 30, 27, 24):  # the longest captions get a smaller type so they always fit the strip in two lines
        font = ImageFont.truetype(FONT_BOLD, size)
        words, lines, cur = text.split(), [], ""
        for w_ in words:
            t = (cur + " " + w_).strip()
            if d.textlength(t, font=font) > W - 280:
                lines.append(cur)
                cur = w_
            else:
                cur = t
        lines.append(cur)
        if len(lines) <= 2:
            break
    top = H - 122
    d.rectangle((0, top, W, H), fill=(8, 26, 38, 255))
    d.rectangle((0, top, W, top + 4), fill=(242, 163, 27, 255))
    y0 = top + 61 - 22 * (len(lines) - 1)
    for i, ln in enumerate(lines):
        d.text((W // 2, y0 + 44 * i), ln, font=font, fill=(255, 255, 255), anchor="mm")
    out = WORK / f"{name}_cap.png"
    img.save(out)
    return out


def hold_seconds(text: str) -> float:
    """Reading time for a caption: about 0.4 s a word, at least 5 s, so a first-time viewer can follow without sound."""
    return max(5.0, 1.5 + 0.4 * len(text.split()))


# ---------------------------------------------------------------------------------------------------- scenes
app = QApplication(sys.argv)
win = MainWindow(app, "light")
win.resize(1600, 798)
win.show()
settle()
win.confirm = lambda *a, **k: True
win.confirm_discard = lambda: True
scenes: list[tuple[str, str, Path]] = []  # (name, narration, picture)


def scene(name: str, text: str, pic: Path) -> None:
    scenes.append((name, text, pic))
    print("scene", name)


scene("s01_title", f"{APP_NAME}. {APP_TAGLINE}. This short tour shows the screens, three task agents that do manual work for "
      "you, and a chat assistant. Everything runs on your computer, offline.", card(APP_NAME, APP_TAGLINE, "c_title"))

scene("s02_empty", "Start with one button. Choose your employee workbook, or drag the file onto the window. The file is only "
      "read. It is never changed and never uploaded.", grab(win, "empty"))

tpl = write_template(WORK / "employees.xlsx")
win.load_file(str(tpl))
pump(lambda: not win.busy and win.session.imported is not None)
win.session.set_month(2026, 12)
win._sync_month_controls()
win.refresh_all()
scene("s03_ready", "ShiftFlow recognises the columns by itself and shows a summary: twenty eight records, all valid. Pick the "
      "month at the top, then press Generate Roster.", grab(win, "ready"))

win.generate()
pump(lambda: not win.busy and win.session.roster is not None)
win.p_overview.views.setCurrentIndex(0)
scene("s04_overview", "The roster is built and independently checked. The Overview shows the numbers that matter: employees, "
      "leave, unassigned people, coverage, understaffed shifts and planned hours. Cards that open a drill down show the people "
      "behind the number. The charts fill the rest of the screen, so nothing needs scrolling.", grab(win, "overview"))

win.p_overview.views.setCurrentIndex(1)
scene("s05_heatmap", "The coverage heatmap shows where staffing is short or generous. Click any cell to see the shift, the "
      "head count, and the people who could cover.", grab(win, "heatmap"))

win.p_overview.views.setCurrentIndex(0)
win.goto(1)
scene("s06_roster", "The Monthly Roster works like a spreadsheet. Names stay frozen, the colour legend names every shift, and "
      "a right click changes a shift or marks leave. Every edit is validated first, and Undo is always one key away.",
      grab(win, "roster"))

win.goto(0)
win.toggle_assistant()
scene("s07_assistant", "Now the assistant. Press Assistant in the sidebar, or Control J. It works offline and is not an AI "
      "model: it reads your open roster and starts tasks for you.", grab(win, "assistant"))

for q in ("how many hours", "show Ravi S"):
    win.assistant.input.setText(q)
    win.assistant.send()
scene("s08_chat", "Ask in plain words. How many hours are planned? Show me Ravi. It answers from the real roster and offers "
      "buttons for what to do next. It never changes data by itself.", grab(win, "chat"))
win.assistant.btn_clear.click()
scene("s08b_clear", "Clear chat erases the conversation and brings back the suggestions. Your roster is not touched.",
      grab(win, "cleared"))

# --- Agent 1: Leave desk
base = grab(win, "base_leave")
dlg = agent_dialogs.LeaveDeskDialog(win, win.session, "Ravi S 8-9 Dec\nEMP003, EMP004 15 Dec to 17 Dec\n"
                                    "8-9 Dec: Priya P and Meera A\ncancel leave EMP003 16 Dec\nJoseph M Sat 5 Dec")
dlg.read()
scene("s09_leave", "Agent one, the Leave desk. Paste leave requests the way people write them. It finds the people and the "
      "dates, skips weekends, and lists every line it could not read. Nothing is dropped silently.",
      over_dialog(base, dlg, "leave1"))
dlg.preview()
scene("s10_impact", "Preview the impact to see new shortages and who could cover. Apply puts all the leave in as one step "
      "that Undo reverses.", over_dialog(base, dlg, "leave2"))
win.apply_leave_parse(dlg.parse)
pump(lambda: not win.busy)
win.goto(1)
scene("s11_applied", "The leave now shows in the roster, the dashboard has refreshed, and the assistant confirms what was done.",
      grab(win, "applied"))

# --- Agent 2: Pre-flight
import shiftsync.services.agents as agents  # noqa: E402

win.goto(0)
base = grab(win, "base_pre")
scene("s12_preflight", "Agent two, the Pre-flight check. It reads the roster like a careful manager: hard rules, people "
      "without shifts, short shifts and workload balance. It says in plain words whether the roster is ready, with a button "
      "for each item.", over_dialog(base, agent_dialogs.PreflightDialog(win, agents.preflight(win.session)), "pre"))

# --- Agent 3: Autopilot
out_dir = WORK / "ShiftFlow exports"
base = grab(win, "base_auto")
ad = agent_dialogs.AutopilotDialog(win, win.session)
ad.folder.setText(str(out_dir))
scene("s13_autopilot", "Agent three, the Month autopilot. It carries employees and rotation history to next month, generates, "
      "checks, saves, and exports the complete workbook. You choose the folder, and nothing is overwritten.",
      over_dialog(base, ad, "auto"))

summary: dict = {}


def fake_box_exec(self):
    summary["text"] = self.text()
    summary["pic"] = over_dialog(grab(win, "base_done"), self, "autodone")
    return 0


QMessageBox.exec = fake_box_exec  # type: ignore[method-assign]
agent_dialogs.AutopilotDialog.exec = lambda self: (self.folder.setText(str(out_dir)), 1)[1]  # type: ignore[method-assign]
win.run_autopilot()
pump(lambda: "pic" in summary, 240)
pump(lambda: not win.busy)
scene("s14_autopilot_done", "Done. January twenty twenty seven is generated, checked, saved to Saved rosters, and exported "
      "to your folder. One action instead of six steps.", summary["pic"])

win.goto(0)
win.view_report()
win.report_dialog.showNormal()  # opens maximised; the offscreen screen is only 800x600
win.report_dialog.setFixedSize(1600, 798)
settle(30)
rp = WORK / "report.png"
win.report_dialog.grab().save(str(rp))
win.report_dialog.hide()
scene("s15_report", "The Monthly Report is a picture, not a page of words. A verdict on top says whether the roster is ready. "
      "Charts show who works which shift, whether every team is covered each week, where people work, hours, night shifts and "
      "leave. Plain notes at the bottom say what to look at, and filters narrow everything. It updates by itself.", rp)

# --- a workbook with duplicate employee IDs: one click repairs it and generates; then Smart Fix on real shortages
win.toggle_assistant() if win.assistant.isVisible() else None
win.load_file(str(ROOT / "tests" / "data" / "expanded_with_duplicates.xlsx"))
pump(lambda: not win.busy and win.session.imported is not None and win.session.imported.errors is not None)
win.session.set_month(2026, 12)
win._sync_month_controls()
win.refresh_all()
win.goto(0)
scene("s16_fixall", "A workbook with repeated employee IDs no longer blocks you. Fix all and Generate merges identical repeats, "
      "gives a different person with the same ID a new one, lists anything unusable, and builds the roster in one click. "
      "Your original file is never changed.", grab(win, "fixall"))
win.generate()
pump(lambda: not win.busy and win.session.roster is not None and win.session.roster.info.month == 12
     and win.session.roster.employees and len(win.session.roster.employees) > 100, 240)
win.p_overview.views.setCurrentIndex(2)
fx = win.p_overview.fix
pump(lambda: not win.busy and fx.table.rowCount() > 0, 240)
n_rec = fx.table.rowCount()
scene("s17_smartfix", "Smart Fix lists each short shift with a verified way to cover it. Tick rows, or press Apply all compatible. "
      "Every move is checked against the hard rules first. The table scrolls sideways to show every column.",
      grab(win, "smartfix"))
if n_rec:
    fx._apply_all()
    pump(lambda: not win.busy and bool(fx._notice), 600)
    settle(30)
    scene("s18_smartfix_done", f"{fx._notice[1].split(' Undo')[0]} The result stays on screen. Press it again for the next round, "
          "and Undo on the Monthly Roster reverses it.", grab(win, "smartfix_done"))
win.p_overview.views.setCurrentIndex(0)

win.btn_theme.click()
win.toggle_assistant()
win.goto(0)
scene("s19_dark", "A matching dark theme is one button away.", grab(win, "dark"))

scene("s20_outro", f"{APP_NAME}. Upload, generate, download. Offline, private, and built to keep monthly scheduling simple.",
      card(APP_NAME, "Upload, generate, download. Offline and private.", "c_end"))

# ---------------------------------------------------------------------------------------------------- stitch
clips, srt, t = [], [], 0.0


def stamp(x: float) -> str:
    return f"{int(x // 3600):02d}:{int(x % 3600 // 60):02d}:{int(x % 60):02d},{int(x % 1 * 1000):03d}"


for i, (name, text, pic) in enumerate(scenes, start=1):
    dur = hold_seconds(text)
    frame = captioned(pic, text, name)
    clip = WORK / f"{name}.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", "25", "-i", str(frame), "-an", "-t",
                    f"{dur:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage", "-pix_fmt", "yuv420p",
                    str(clip)], check=True)
    clips.append(clip)
    srt.append(f"{i}\n{stamp(t)} --> {stamp(t + dur)}\n{text}\n")
    t += dur
lst = WORK / "list.txt"
lst.write_text("".join(f"file '{c}'\n" for c in clips))
final = OUT / "ShiftFlow_Walkthrough.mp4"
subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                "-an", "-movflags", "+faststart", str(final)], check=True)
(OUT / "ShiftFlow_Walkthrough.srt").write_text("\n".join(srt), encoding="utf-8")
(OUT / "CAPTIONS.txt").write_text("\n\n".join(f"[{n}] {tx}" for n, tx, _p in scenes) + "\n", encoding="utf-8")
print("video", final, f"{t:.1f}s", "scenes", len(scenes))
win.session.unsaved = False
shutil.rmtree(WORK, ignore_errors=True)
