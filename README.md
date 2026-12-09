# ShiftSync 3.0 - Offline Monthly Workforce Scheduler

A desktop app (Python 3.12+, PySide6) that turns an Excel list of employees into a validated monthly
shift roster and exports it back to Excel. **Fully offline**: no AI, no network or API calls, no database,
no login, no hidden caches. The uploaded `.xlsx` is the only input; the exported `.xlsx` is the only output.
Optimisation uses Google OR-Tools CP-SAT running locally.

Version 3.0.0 - rules version 2.0-rules-1. Read alongside:
[docs/ALGORITHM_NOTES.txt](docs/ALGORITHM_NOTES.txt) (deep algorithm notes),
[docs/WORKFLOW.txt](docs/WORKFLOW.txt) (working flow), [docs/BENCHMARKS.md](docs/BENCHMARKS.md),
[docs/LICENSING_PACKAGING_UAT.md](docs/LICENSING_PACKAGING_UAT.md).

## 1. Install

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"            # or: pip install -r requirements.lock
```

Headless Linux needs Qt's runtime libraries (e.g. `sudo apt-get install -y libegl1 libgl1 libxkbcommon0 libdbus-1-3 libfontconfig1`).

Offline install: on a connected machine `pip download -r requirements.lock -d wheels`, copy the folder, then
`pip install --no-index --find-links wheels -r requirements.lock`.

## 2. Run the entire thing

```bash
python -m shiftsync                # start the app (add --dark or --light to force a theme)
```

Everything else, end to end:

```bash
python benchmarks/make_samples.py          # regenerate samples/ (template, input, Dec 2026, Jan 2027)
ruff check .                               # lint
mypy shiftsync                             # types
QT_QPA_PLATFORM=offscreen pytest tests -q  # all tests (offscreen = no display needed)
python benchmarks/run_benchmarks.py        # 100 / 1000 / 5000 / 10000 employees -> docs/BENCHMARKS.md (about 2.5 minutes)
```

**Shifts are generated per team** (default pooling is the whole team across its locations; `Team + location pools` is a setting). On the **Overview** dashboard the **Team** filter shows one team's shift for every week of the month, with phone numbers; the head-count chart follows the filter.

**Per-person settings (leave, fixed shift, start/end dates).** Click **Leave & fixed shifts** (top bar or Import page): step 1 choose the team, step 2 choose the employee, step 3 set a fixed shift, start / last working day and planned leave ranges, then *Save this employee*. Regenerate to apply. **New roster** (top bar) starts the next roster from the first step.

**The three actions: Upload -> Generate -> Download.**
1. **Upload** - click **Choose workbook** (or drag the `.xlsx` onto the window). Columns are detected automatically. A one-line
   summary appears (records, valid, invalid, duplicates, locations, teams, people with restrictions) and **Validation report**
   lists every finding with row, column, reason and a recommended fix. Nothing is silently dropped.
2. **Generate** - one click. The default policy (roster-date weekend, 48 h weekly cap, team pools) is applied; Settings (sidebar)
   only matters if you want something different. You stay on the **Overview**: KPIs, heatmap, Smart Fix, fairness.
3. **Download Excel** - top bar (Ctrl+S). The roster is validated and re-opened for verification before it is kept.

**Overview** (everything on one screen): KPI cards (click a card for the exact people/dates behind the number), tabs **Team shifts**,
**Coverage heatmap** (week/date x pool x shift; green/yellow/red/blue/grey with text such as `2/3`; click a cell for the
requirement, assigned, difference, eligible people and recommended fixes), **Smart Fix** (verified, ranked recommendations with
Apply ticked / Apply all compatible) and **Workload & fairness**. Buttons: **Validation report**, **What-if...**.

**Monthly Roster**: select cells (Ctrl/Shift-click, drag), **right-click -> Set week to S1/S2/S3, Mark leave, Remove leave, Copy,
Paste**; **Edit selected...** (bulk); **Leave...** (search people, dates, impact preview); **Undo/Redo** (Ctrl+Z / Ctrl+Y, 50 steps);
Ctrl+C / Ctrl+V of S1/S2/S3/LV blocks; **More exports** (filtered employees, workforce summary, coverage report, exceptions).
Every edit is validated against all hard rules first; a refused edit changes nothing and names the rule.
**Next month** (top bar): carries employees, policy, restrictions and rotation history forward, drops expired leave, moves the month.

## 3. Architecture

```
shiftsync/
  domain/       Shift, Employee, SchedulingPolicy, CoverageTable, RotationHistory, Roster   (pure data)
  scheduling/   calendar_utils, builder, allocation, rotation (round robin), optimization (CP-SAT),
                diagnostics, validator (independent)
  excel/        safety, normalizer, reader, writer, template
  services/     generate, analytics, export, session, ops (bulk edit, leave, incremental regeneration, compare),
                insights (import summary, heatmap, KPIs/drill-down, Smart Fix, fairness), whatif, errors
  ui/           theme, icons, main_window, pages/, widgets/, models/, workers/
```

```
 .xlsx --safety--> reader --> Employees/Coverage/History --> generate --> round robin | CP-SAT
                                                                 |
                      export <-- verify (re-open + validate) <-- validator <-- builder (day cells)
```
Layers only depend downwards (domain <- scheduling <- excel/services <- ui). The validator never imports the solver.

## 4. Algorithm (summary; full detail in docs/ALGORITHM_NOTES.txt)

**Calendar.** Days per month come from `calendar.monthrange` (28/29/30/31, leap years incl. 2100 not leap).
Scheduling unit is the Monday-week; a person has one shift per week, partial first/last weeks included.

**Rotation.** S1 -> S2 -> S3 -> S1, one step per week. Round robin: within a (team, location) pool, member `i`
(sorted deterministically) has `shift = (i mod 3 + week_index) mod 3`. Example, pool of 7:

| Week | S1 / S2 / S3 head-count |
|---|---|
| A | 3 / 2 / 2 |
| B | 2 / 3 / 2 |
| C | 2 / 2 / 3 |

`week_index` counts weeks from a Monday anchor (default 2020-01-06) so months stitch together.

**Strategy AUTO.** Round robin when there are no coverage rules, restrictions or strict-weekend conflicts;
otherwise (or if the independent validator rejects the round-robin result) CP-SAT with binary `x[employee, week, shift]`
and a lexicographic objective: coverage deficits S1/S2/S3, excess, rotation deviations, fairness, tie-break.
Infeasible input gets a relaxation-based explanation in plain language.

**Weekend conflict (decision required).** Friday S2 ends 00:30 Saturday, but Saturday is a weekly off. Generation is
blocked until you pick:
- `STRICT_CALENDAR` - Saturday is off for everyone; choose a Friday mode: `ALTERNATE` (S2A ends 23:45), `EXEMPT` (XO), or `NONE` (S2 impossible in weeks with a Friday).
- `ROSTER_DATE` - shift belongs to its start date; the 00:30 tail is accepted, with an explicit acknowledgement recorded in the export.

**Status codes.** S1 09:00-18:15, S2 15:15-00:30, S3 00:15-09:30, S2A, WO, LV, NA, XO.

## 5. Input workbook schema

| Sheet | Columns / purpose |
|---|---|
| Employees (required) | Employee ID, Employee Name*, Team*, Location, **Phone Number**, Allowed Shifts, Fixed Shift, Start Date, End Date, Active (column order is free; headers are matched by name, e.g. "Team Name", "Mobile", "Contact Number") |
| Coverage | Team, Location, Week/Date, Target/Min/Max for S1-S3 (soft target, hard min/max; date > week > default, location > team) |
| Policy | default settings |
| Rotation History | last shift, week Monday, cumulative weeks per shift |
| Availability | leave dates |
`*` required. Phone numbers are kept as text (`+91 ...` and leading zeros survive) and appear in the roster inspector, the dashboard team view and the exported Employees / Employee Rotation sheets. Example in your layout: `samples/ShiftSync_Input_Team_Phone_Example.xlsx`. Formulas, macros, external links and over-size files are rejected. Use "Download template" for the exact layout.

## 6. Output workbook (10 sheets)

Roster, Team Summary, Employee Rotation, Assignment Detail, Shift Timings & Policy, Validation & Exceptions,
Employees, Rotation History, Coverage, Policy. Strings are forced to text (no formula injection); the file is
written atomically, re-opened and re-validated, and the app refuses to overwrite its input.
Examples: [samples/](samples/) (`ShiftSync_Roster_2026-12.xlsx`, `ShiftSync_Roster_2027-01_continuation.xlsx`).

## 7. Fairness and honest limits

- Fairness = even spread of weeks per shift (max-min minimised) over the history in the workbook; not hours, not preferences.
- Without repeats, flexible rotation cannot keep a fixed 4/3/3 head-count each week with all overflow in one shift; such targets appear as **soft gaps** you must acknowledge. Strict cycle with fixed quotas is proven infeasible and reported as such.
- 11 h minimum rest and weekly-hour limits are organisational settings, **not legal advice** for any jurisdiction.
- **Download Excel** always exports the complete roster; filtered / per-team / report exports are separate items under *More exports* on the Monthly Roster. CP-SAT results may be `FEASIBLE` (time limit) and are labelled so.
- The benchmark runs report soft target-gap rows (teams of 25 cannot match the default balanced targets every day); they are legal but need acknowledgement before export.
- Round robin used here ignores coverage ("simple case" only); CP-SAT performance at very large pools was not benchmarked.

## 8. Test results (this repository, Linux, Python 3.13, measured today)

| Check | Result |
|---|---|
| `pytest tests` | **194 passed** (unit, property-based/hypothesis, integration incl. offline test, GUI offscreen) |
| `ruff check .` | clean |
| `mypy shiftsync` | clean (UI modules have a relaxed override in `pyproject.toml`) |

The tests include: month lengths and leap years, rotation properties, strict-cycle infeasibility diagnostics,
weekend policies, history carry-forward without double counting, Excel safety rejections, export round trip,
the offline guarantee (sockets blocked; no DB/HTTP/AI libraries imported), and GUI flows with a large grid.
GUI was also checked visually in light and dark themes through screenshots.

## 9. Performance (details: docs/BENCHMARKS.md and docs/ENHANCEMENT_REPORT_3_0.md; 4 cores, 16 GiB)

| Employees | Import | Generate+validate | Dashboard analytics | Export | Total (import+generate+export) | Peak RSS |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 0.03 s | 0.01 s | 0.01 s | 0.73 s | 0.77 s | 117 MiB |
| 1,000 | 0.27 s | 0.15 s | 0.11 s | 6.05 s | **6.47 s** | 121 MiB |
| 5,000 | 1.33 s | 0.65 s | 0.49 s | 32.3 s | 34.3 s | 137 MiB |
| 10,000 | 2.82 s | 1.28 s | 0.88 s | 64.1 s | **68.2 s** | 160 MiB |

Measured targets: simple generation for 1,000 employees 0.15 s (target < 1 s, **met**); dashboard filter 9-39 ms and employee search
17-23 ms (target < 200 ms, **met**). **Not met:** 1,000 employees end-to-end < 5 s (6.5 s) and 10,000 < 30 s (68 s). Excel export
dominates (openpyxl cell serialisation); XlsxWriter writes the biggest sheet about 4x faster in a micro-benchmark, so porting
`excel/writer.py` is the recommended next step. CP-SAT paths (leave, fixed shifts, coverage limits) are bounded by the solver time limit.

## 10. Packaging and licensing

`pip install pyinstaller && pyinstaller packaging/shiftsync.spec --noconfirm` (build on the target OS).
**No Windows build was made or tested in this environment.** PySide6 is LGPL-3.0 (use the one-folder build, ship the
licence), OR-Tools Apache-2.0, openpyxl MIT, defusedxml PSF - confirm with counsel before commercial distribution.
Details and a UAT checklist: docs/LICENSING_PACKAGING_UAT.md.

## 11. Pitch script (3-5 minutes)

1. **Problem (30 s).** Monthly rosters for rotating S1/S2/S3 shifts are built by hand in Excel: slow, unfair, and one
   wrong Friday-night shift breaks a weekend rule nobody noticed.
2. **What it is (30 s).** ShiftSync is a desktop app. Drop in your employee workbook, choose a month, get a validated roster
   workbook. It never leaves your machine - no cloud, no AI, no database, no login.
3. **Demo (90 s).** Open `samples/ShiftSync_Sample_Input.xlsx`; show the import checks; pick December 2026; note the app
   *refuses to guess* the weekend policy - the Friday 00:30 Saturday conflict - and make the choice. Generate in about a
   second, scroll the colour-plus-code grid, flip dark mode, override one cell and watch it re-validate, export.
4. **Trust (45 s).** A separate validator re-derives every rule from the cells; the exported file is re-opened and re-checked;
   infeasible requests get a plain-language reason instead of a silent bad roster.
5. **Continuity (30 s).** Open the exported file as next month's input: rotation continues, no double counting.
6. **Proof and honesty (30 s).** 194 automated tests; 1,000 employees import-to-export in about 6.5 seconds; limits stated up front
   (organisational rest rules, soft gaps, no Windows build yet).
7. **Ask (15 s).** Pilot with one team for one month; compare against the manual roster.

## 12. Change log (regenerated on each major update)

- 3.0.0 - Decision-support release. Upload -> Generate -> Download with drag-and-drop, import summary and searchable validation report; Overview with drill-down KPIs, coverage heatmap, Smart Fix (deterministic, validator-verified), workload & fairness and What-if; Monthly Roster with multi-select, right-click quick edit, bulk edit, copy/paste, leave dialog with impact preview, Undo/Redo, filtered and report exports; leave handled in place (or team-only regeneration when the rules require it); manual overrides survive regeneration when still valid; one-click Next month; plain-language errors and a PII-free diagnostic log; Download button in the top bar; export writer ~20% faster (cached cell styles). 40 new tests (194 total). Fixed: style cache must be per workbook.

- 2.3.0 - Two-screen UI: only **Overview** and **Monthly Roster** in the navigation (Settings and Coverage reached by button). Overview fills the window with no vertical scrolling; import is one big **Choose workbook** button that opens the file dialog (template download, column mapping and validation-result panel removed from the main UI). Planned **Hours** per person (9.25 h/day plus the 0.5 h Saturday tail of Friday S2) in the dashboard, roster grid, inspector and export. Default weekend policy ROSTER_DATE with a 48 h weekly cap. 4 new tests (154 total).
- 2.2.0 - Per-person settings behind a button: **Leave & fixed shifts** opens Team, then Employee, then that person's fixed shift, start/end dates and planned leave dates (leave is shown as LV and never scheduled; changing anything marks the roster stale so it must be regenerated). **New roster** starts again from step 1 (asks first if the roster is unsaved; month and policy are kept). Column mapping is hidden by default (columns are auto-detected) and is shown by the **Column mapping...** button, or automatically when an import has errors. The exported Employees sheet now carries a Leave Dates column so leave round-trips. 10 new tests (150 total).
- 2.1.1 - **Fix: Generate crashed with "'str' object has no attribute 'value'" when the policy was chosen in the Settings page** (Qt returned plain strings for the enum choices; now converted back, with a regression test). Generate without a weekend policy now opens a chooser dialog instead of only an error. Formal light theme: navy sidebar, blue top bar, tinted status banners, navy table headers, soft-blue selection (dark theme unchanged).
- 2.1.0 - Phone Number column (import, template, exports, inspector); default pooling is now per team; Overview dashboard team filter with per-week shifts; 4 new tests (138 total).
- 2.0.0 - first complete release: round robin + CP-SAT, independent validator, weekend policy selection, history carry-forward,
  10-sheet export, light/dark UI, tests, benchmarks, docs.
