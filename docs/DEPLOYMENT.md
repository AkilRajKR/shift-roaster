# ShiftFlow 3.5.1 - deployment guide

ShiftFlow ships in two forms. Pick the one that matches how your team will use it.

| | Desktop app (recommended for real employee data) | Web edition (Vercel) |
|---|---|---|
| Runs | On each manager's Windows, Mac or Linux PC | In a browser, from your Vercel URL |
| Employee data | Never leaves the computer | Sent to the server for each request, not stored |
| Features | Everything: editing, leave, Smart Fix, assistant and agents, saved rosters, next month, what-if, reports | Upload, generate, overview, roster, report, Excel download |
| Size limits | Tested to 10,000 employees | 800 employees, 4 MB workbook, 6 s solver time per team |
| Login | Not needed (it is a local program) | None: anyone with the URL can use it |

---

## 1. Desktop app

### 1.1 Run from source (any OS, Python 3.12 or newer)
```bash
pip install -e ".[gui]"
python -m shiftsync
```
Add `--dark` or `--light` to choose the theme. Saved rosters go to `~/.shiftsync` (set `SHIFTSYNC_HOME` to move them).

Check an install without opening a window:
```bash
python -m shiftsync --self-test
```
It builds the sample workbook in a temporary folder, generates December 2026 twice (once with the rotation, once with
leave so the OR-Tools solver runs), validates both, exports the complete workbook and prints six PASS lines. Exit code 0
means everything works.

### 1.2 Build a Windows program (one-folder build)
Build on Windows itself; PyInstaller cannot build a Windows program from Linux or Mac.
```bash
pip install -e ".[gui]" pyinstaller
pyinstaller packaging/shiftflow.spec --noconfirm
```
The result is `dist/ShiftFlow/` with `ShiftFlow.exe` and the leaf-cycle icon. The spec uses `packaging/launcher.py` as its
entry script and finds the project from its own location, so it works from any folder and with an editable install. Zip that folder, or wrap it in an
installer (Inno Setup or similar). Keep the one-folder build: PySide6 is LGPL, and the one-folder layout keeps its
libraries replaceable (see `docs/LICENSING_PACKAGING_UAT.md`).

**Check the build** on a clean Windows PC, from a Command Prompt:
```bash
start /wait dist\ShiftFlow\ShiftFlow.exe --self-test
echo %errorlevel%
```
`0` means all six steps passed. The program has no console window, so the detailed result is written to
`ShiftFlow_self_test.txt` in your home folder.

What was verified here: the same spec was built on Linux (PyInstaller, one folder, 391 MB) and `ShiftFlow --self-test`
passed all six steps inside the built program, solver included. The 3.5.0 spec did **not** work: the built program
stopped at once with "attempted relative import with no known parent package". 3.5.1 fixes that. A Windows build was not
possible here, so run the check above once on Windows.

**Then a hands-on check:** open the app, choose `samples/scenarios/01_Even_Rotation_Team_Sizes_3_15_20_5.xlsx`,
Generate, open Monthly Report, Export > Complete Roster and Report, and confirm the workbook opens in Excel.
An unsigned `.exe` shows a SmartScreen warning; a code-signing certificate removes it.

---

## 2. Web edition on Vercel

### 2.1 What Vercel uses from this repo
| File | Purpose |
|---|---|
| `app.py` | Entrypoint module: `from shiftsync_web.server import app` |
| `pyproject.toml` -> `[tool.vercel] entrypoint = "app:app"` | Tells Vercel which object is the web app (module `app`, object `app`) |
| `pyproject.toml` -> `dependencies` | openpyxl, defusedxml, ortools, tzdata, flask. The desktop window library (PySide6) is only in the `gui` extra, so Vercel does not install it |
| `.python-version` | `3.12` |
| `.vercelignore` | Leaves out tests, docs, samples, benchmarks, packaging, the desktop UI and caches |

Nothing else is needed: no `vercel.json`, no build command, no `requirements.txt`.

### 2.2 Deploy
1. Put the code on GitHub (the repo can stay private).
2. In Vercel: **Add New > Project**, import the repo.
3. **Framework Preset: Other. Root Directory: empty** (the repo root). Leave the build, output and install commands empty.
4. If an older deploy set Root Directory to `site`, clear it: that folder no longer exists.
5. Deploy. Open the URL and upload a workbook.

Without GitHub, from the repo root:
```bash
npm i -g vercel
vercel --prod
```

### 2.3 What was verified before shipping (3.5.1)
The repo was copied the way `.vercelignore` filters it (49 files, 576 KB), installed into a clean Python 3.12
environment with `pip install .`, and run through the real entrypoint:

| Check | Result |
|---|---|
| Installed size | 203 MB (PySide6 not installed). Vercel's Python bundle limit was about 250 MB when this was written; check the current figure |
| Entrypoint `app:app` | Resolves to the Flask app; PySide6 is never imported |
| `GET /` | 200, the start page (42 KB) |
| `GET /api/template` | 200, the Excel template |
| Unknown address / wrong method | 404 / 405 with a plain message (fixed in 3.5.1; it was a 500 before) |
| `01_Even_Rotation...` | Generated in 0.06 s, complete workbook exported (8 sheets) |
| `03_One_Person_On_Leave` | Generated in 0.12 s with the solver, roster exported |
| `16_Duplicate_IDs_Auto_Repair` | Repaired and generated in 0.03 s, report exported |
| `11_Coverage_Hard_Minimum_Impossible` | Refused with "A roster could not be built from this workbook." and the reason |
| `29_Wrong_Workbook_Not_An_Employee_List` | Refused with "No employee list was found in this workbook." |
| `26_Mixed_Constraints_100_Employees` | Generated in 10.1 s (the solver uses up to 6 s per team) |

### 2.4 If the Vercel build or a request fails
| Message | Fix |
|---|---|
| `PYTHON_ENTRYPOINT_NOT_FOUND` ... "app.py" ... | The entrypoint must be `app:app` (module:object). It is, from 3.5.0 on: pull the latest code |
| `No python entrypoint found` | Root Directory points at a sub-folder. Clear it |
| Bundle too large | Remove `ortools` from `dependencies`. The site then handles only workbooks with no leave, restrictions or targets, and says so for the rest |
| A request times out on a large workbook | The function time limit was reached. Raise the project's function duration in Vercel if your plan allows it, or use the desktop app |
| "That file is larger than 4.0 MB" | Use the desktop app. Vercel caps a request body near 4.5 MB, so `SHIFTFLOW_MAX_UPLOAD_BYTES` cannot usefully go much higher |
| More than 800 employees | Set the environment variable `SHIFTFLOW_MAX_EMPLOYEES` in Vercel, keeping the time limit in mind |

### 2.5 Before sharing the URL
- **Privacy:** every upload is sent to Vercel's servers. The page says so above the Generate button. Use the desktop app for data that must not leave the company network.
- **No login:** anyone with the URL can use the site. Vercel's deployment protection (password or Vercel login) can restrict it.
- **Logs:** the server logs only the error type, never cell contents or names.

---

## 3. Release checklist
```bash
ruff check .
mypy shiftsync shiftsync_web app.py
QT_QPA_PLATFORM=offscreen pytest tests
```
All three must pass, then run `python -m shiftsync --self-test` on the built program. `tests/gui/test_buttons.py` clicks every button and menu item in every state, and
`tests/web/test_web.py` checks the Vercel entrypoint and the web API.
