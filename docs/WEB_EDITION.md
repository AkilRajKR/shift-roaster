# ShiftFlow web edition (Vercel)

A small web front end for the same engine as the desktop app. Upload an Excel workbook, pick the month, get the roster,
the visual report and the Excel files back. It lives in `shiftsync_web/` (about 600 lines) and reuses `shiftsync/` unchanged:
the same importer, repair step, rotation/CP-SAT engines, independent validator, report builder and exporters.

## What it is, and what it is not
| | Desktop app | Web edition |
|---|---|---|
| Where data goes | stays on the computer | the workbook is sent to the server for the length of one request; nothing is stored |
| Employees | tested to 10,000 | up to 800 (`SHIFTFLOW_MAX_EMPLOYEES`) and 4 MB per workbook |
| Solver time | policy value | 6 s (`SHIFTFLOW_SOLVER_SECONDS`) |
| Editing, Smart Fix, agents, assistant, saved rosters, next month | yes | no: generate, review, download |
| Offline | yes | no |

The web edition is stateless on purpose: the browser re-sends the workbook for each action (generate, then each download).
A serverless function has no place to keep a roster between requests, and keeping none is also what makes the privacy
statement true. The offline rules in `CLAUDE.md` apply to the desktop app; `tests/integration/test_offline.py` still checks it.

## Files
| File | Job |
|---|---|
| `app.py` | Vercel entrypoint; exposes `app` |
| `shiftsync_web/server.py` | Flask routes: `/`, `/api/health`, `/api/template`, `/api/generate`, `/api/export` |
| `shiftsync_web/pipeline.py` | one request: size checks, import, automatic repair, generate, validate, JSON summary, export bytes |
| `shiftsync_web/static/index.html` | the single page (plain HTML, CSS and JavaScript; no CDN, no build step) |
| `.vercelignore`, `.python-version`, `[tool.vercel]` in `pyproject.toml` | deployment settings |
| `shiftsync/brand.py` | palette and logo shared with the desktop app; the server fills the page's `{{LOGO}}`, `{{FAVICON}}` and `{{LEAF}}` slots from it |

`/api/generate` takes the raw `.xlsx` as the request body with `?year=&month=&name=`. `/api/export` takes the same plus
`kind=roster|complete|report` and `ack=1` (the person confirmed they have seen soft staffing gaps; hard-rule violations
can never be exported).

## Run it locally
```bash
pip install -e .                      # Flask, openpyxl, OR-Tools; no Qt needed
flask --app app run                   # http://127.0.0.1:5000
```

## Deploy to Vercel
1. Push the repository to GitHub (a private repository is fine).
2. In Vercel choose Add New, Project, import the repository.
3. Leave **Root Directory** empty (the repository root), set **Framework Preset** to **Other**, leave the build and
   install commands empty. `pyproject.toml` names the entrypoint as `[tool.vercel] entrypoint = "app:app"` (module `app.py`,
   object `app`); Vercel installs the dependencies from `pyproject.toml` and serves that object. The value must be in
   `module:object` form: `"app.py"` is rejected with PYTHON_ENTRYPOINT_NOT_FOUND.
4. Deploy, then open the URL and try the sample workbook in `samples/`.

Why the desktop and web dependencies are split: `PySide6` (several hundred MB) is now the optional extra `gui`, so the
default install is what the web function needs. Desktop users run `pip install -e ".[gui]"`; developers use `".[dev]"`.

## Known limits and risks (read before relying on it)
- **Not verified on Vercel from here.** Vercel's documentation could not be reached from the build environment, so the
  settings above come from the entrypoint error Vercel itself printed plus general knowledge of the platform. Treat the first
  deployment as the real test and read its build log.
- **Bundle size.** OR-Tools pulls in NumPy and pandas; the install is about 200 MB against a function limit of roughly
  250 MB unzipped. If the build says the bundle is too large, the fallback is to drop `ortools` from `dependencies`: the web
  page then handles workbooks with no leave, restrictions or targets (the deterministic rotation), and answers anything that
  needs the solver with a plain "needs the constraint solver" message (HTTP 501).
- **Time limit.** Default serverless duration is short. Generating the 161-person sample takes about 0.1 s and the sample with
  leave about 0.3 s (CP-SAT), but a large workbook with many constraints can run into the solver cap or the platform limit.
- **Body size.** Serverless requests and responses are capped (about 4.5 MB), hence the 4 MB workbook limit.
- **Privacy.** Employee data reaches the server. The page says so above the Generate button. Do not host it for real
  employee data without agreeing that with whoever owns the data. There is no login, so anyone with the URL can use it.
