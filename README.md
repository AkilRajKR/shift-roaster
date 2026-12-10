# ShiftSync 3.1 - Offline Monthly Workforce Scheduler

A desktop app (Python 3.12+, PySide6) that turns an Excel list of employees into a validated monthly
shift roster and exports it back to Excel. **Fully offline**: no AI, no network or API calls, no database,
no login. The only thing it keeps between runs is the optional local **Saved rosters** folder (section 2). The uploaded `.xlsx` is the only input; the exported `.xlsx` is the only output.
Optimisation uses Google OR-Tools CP-SAT running locally.

Version 3.1.1 - rules version 2.0-rules-1. Read alongside:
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

**Per-person settings (leave, fixed shift, start/end dates).** Click **Leave & fixed shifts** (sidebar): step 1 choose the team, step 2 choose the employee, step 3 set a fixed shift, start / last working day and planned leave ranges, then *Save this employee*. Regenerate to apply.

### The roster lifecycle (3.1): the screen adapts to where you are

| State | What the top bar shows | What the Overview shows |
|---|---|---|
| **No roster** | month, **Generate Roster** (disabled) | one big **Choose workbook** button |
| **Workbook imported** | month, file + employee count, **Change file**, **Generate Roster** | "ready for <month>", import summary, **Validation report** |
| **Roster generated** | month, file, **Unsaved / Saved / Modified** badge, **New Roster ▾**, **Regenerate**, **View Monthly Report**, **Export ▾** | essential monthly figures, KPI cards, heatmap, Smart Fix, fairness |
| **Saved roster opened** (from **Saved rosters ▾**) | the same actions; the badge says whether you changed it | the saved month with a banner saying it is a saved roster |

Nothing irrelevant is shown: no upload controls once a roster exists, no Generate button next to Regenerate.

**New Roster ▾** is one compact menu with four different purposes:
- **Generate for Next Month**: keeps employees, restrictions, policy and the **rotation history of the month on screen**, drops leave that has already passed, moves one month on and generates.
- **Generate for a Different Month...**: pick any month; the dialog tells you first whether rotation continues from a roster of the month before (this session's or a saved one) or starts fresh.
- **Generate Using a New Excel File...**: pick a workbook, import it and generate for the selected month.
- **Regenerate Current Month**: recalculate this month from the current employees, leave and settings. **Approved manual changes that still pass the rules are kept** (any that no longer fit are reported, never lost silently). **Undo** (Ctrl+Z on the Monthly Roster) brings the previous roster back. If the generation fails, the roster on screen stays untouched.

Before any of these replaces the roster on screen and it has changes that are neither saved nor exported, a dialog offers **Save to saved rosters**, **Export Excel...**, **Continue without saving** or **Cancel**. Nothing is overwritten or discarded silently.

**Saved rosters ▾** (top bar, appears once something is saved): one entry per month with employee count and validation status. Opening one re-validates it with the independent validator, then you can review, edit (all edits are rule-checked) and export it like any roster. Each saved month holds the assignments, employees, coverage, approved manual changes (overrides), the rotation history it started from and the rotation history the next month continues from. Exporting a roster (Monthly Roster or Complete) also saves it; **Export ▸ Save to saved rosters** saves without exporting. A different roster already saved for the same month is never replaced without asking, and the replaced file is kept under `archive/` (newest 5 per month).
- Where: `~/.shiftsync/history/YYYY-MM.json` (set `SHIFTSYNC_HOME` to move it). Plain JSON, no pickle, file mode 0600, written atomically. It **contains employee names, IDs, teams, locations and phone numbers**; it never leaves the computer. Delete the folder at any time to forget everything. A file that cannot be read is listed and left alone.
- Badge: **Unsaved** (not in Saved rosters), **Saved** (identical to the stored copy; Undo back to it shows Saved again), **Modified** (changed since saved).

**The Monthly Report** is available as soon as a roster exists (nothing to generate separately). The Overview shows only the essentials (working days, assigned / unassigned, coverage, scheduling exceptions, hard-rule violations); **View Monthly Report** opens a maximised, non-modal window with filters (**location, team, shift, week**) and expandable sections:
1. **Shift-wise**: employees, monthly shift-days, average per day, required vs assigned, shortage, excess, hours; weekly and daily allocation.
2. **Location-wise**: employees, S1/S2/S3 days, available, on leave, hours; team-wise allocation by location; coverage shortages (requirements are per team when pooling is per team, and the report says so).
3. **Employee-level**: ID, name, location, team, shifts, working days, hours, night-shift days, leave days, weekly offs, weekly rotation, exceptions; leave list; **rotation history** (before this month / carried to next month).
4. **Weekly**: per Monday-week: employees on each shift, leave days, hours, rotation changes, shortages; location coverage per week; each person's shift per week. Partial weeks at the month edges are labelled and count only days inside the month.
5. **Compliance**: hard-rule violations (must be zero in any exportable roster) separated from soft / advisory items (rotation exceptions, soft target gaps, unassigned people, approved manual changes), grouped by category (rule, restriction, rotation, working hours, staffing).
6. **Comparison with the previous month**: only when that roster exists (in this session or saved): employees, shift-days, night shifts, hours, leave, coverage and rotation continuity (followed the cycle / repeated / other). Otherwise the section is not there.
The report refreshes by itself after every edit, leave change, Smart Fix, undo or regeneration; per-employee figures are recomputed only for the people whose cells changed.

**Export ▾**: **Monthly Roster** (the 10-sheet roster workbook), **Monthly Analytical Report** (report only; allowed even when the roster has findings, because it documents them) and **Complete Roster and Report** (the roster grid plus the report; same safety rules as a roster export). Files are named `ShiftSync_Roster_2026_12.xlsx`, `ShiftSync_Report_2026_12.xlsx`, `ShiftSync_Roster_and_Report_2026_12.xlsx`. The report workbook has these sheets, and a sheet with nothing to say is not created: **Monthly Summary** (plus the comparison when available), **Employee Roster** (complete only), **Location Analysis**, **Shift Analysis**, **Weekly Analysis**, **Employee Summary**, **Leave Summary** (only if someone has leave), **Coverage and Exceptions** (only if there is something to list) and **Rotation History**. Frozen header rows, filters, readable widths and the same shift colours as the roster. Written to a temp file, re-opened and checked, then moved into place; the app never overwrites its input.

**The three actions: Upload -> Generate -> Export.**
1. **Upload** - click **Choose workbook** (or drag the `.xlsx` onto the window). Columns are detected automatically. A one-line
   summary appears (records, valid, invalid, duplicates, locations, teams, people with restrictions) and **Validation report**
   lists every finding with row, column, reason and a recommended fix. Nothing is silently dropped.
2. **Generate** - one click. The default policy (roster-date weekend, 48 h weekly cap, team pools) is applied; Settings (sidebar)
   only matters if you want something different. You stay on the **Overview**: KPIs, heatmap, Smart Fix, fairness.
3. **Export** - top bar (Ctrl+S exports the Monthly Roster). The roster is validated and re-opened for verification before it is kept.

**Overview** (everything on one screen): KPI cards (click a card for the exact people/dates behind the number), tabs **Team shifts**,
**Coverage heatmap** (week/date x pool x shift; green/yellow/red/blue/grey with text such as `2/3`; click a cell for the
requirement, assigned, difference, eligible people and recommended fixes), **Smart Fix** (verified, ranked recommendations with
Apply ticked / Apply all compatible) and **Workload & fairness**. Button: **What-if...**.

**Monthly Roster**: select cells (Ctrl/Shift-click, drag), **right-click -> Set week to S1/S2/S3, Mark leave, Remove leave, Copy,
Paste**; **Edit selected...** (bulk); **Leave...** (search people, dates, impact preview); **Undo/Redo** (Ctrl+Z / Ctrl+Y, 50 steps);
Ctrl+C / Ctrl+V of S1/S2/S3/LV blocks; **More exports** (filtered employees, workforce summary, coverage report, exceptions).
Every edit is validated against all hard rules first; a refused edit changes nothing and names the rule.

## 3. Architecture

```
shiftsync/
  domain/       Shift, Employee, SchedulingPolicy, CoverageTable, RotationHistory, Roster   (pure data)
  scheduling/   calendar_utils, builder, allocation, rotation (round robin), optimization (CP-SAT),
                diagnostics, validator (independent)
  excel/        safety, normalizer, reader, writer, template
  services/     generate, analytics, export, session, ops (bulk edit, leave, incremental regeneration, compare),
                insights (import summary, heatmap, KPIs/drill-down, Smart Fix, fairness), whatif, errors,
                report (the one monthly-report calculation), serialize + history_store (Saved rosters)
  excel/        ... report_writer (analytical report workbook; renders the same tables the report window shows)
  ui/           theme, icons, main_window, pages/, widgets/ (report_dialog, lifecycle_dialogs, ...), models/, workers/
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

## 6. Output workbooks (roster: 10 sheets; report: up to 9, see section 2)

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
| `pytest tests` | **248 passed** (unit, property-based/hypothesis, integration incl. offline test, GUI offscreen) |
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

**Lifecycle and report timings (3.1, same machine, measured with a throw-away script, one run each, so treat as indicative):**

| Employees | Build report | Rebuild after 1 edit | Save to Saved rosters (file) | Open + re-validate | Export report | Export complete |
|---:|---:|---:|---:|---:|---:|---:|
| 100 | 0.01 s | 0.01 s | 0.01 s (0.1 MB) | 0.02 s | 0.13 s | 0.22 s |
| 1,000 | 0.18 s | 0.12 s | 0.12 s (1.1 MB) | 0.16 s | 1.1 s | 2.1 s |
| 10,000 | 1.5 s | 0.94 s | 1.2 s (11.4 MB) | 1.95 s | 11.3 s | 22.0 s |

Exports run on a worker thread (the window stays responsive). Building the report, saving and opening a saved roster run on the
window thread: unnoticeable up to a few thousand employees, a 1-2 second pause at 10,000. Listing the saved months is cached
(0.2 ms warm). The report is only recomputed per changed employee, but the coverage tables are rebuilt after each edit, which is
why "rebuild after 1 edit" is not much faster than a full build.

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
6. **Proof and honesty (30 s).** 248 automated tests; 1,000 employees import-to-export in about 6.5 seconds; limits stated up front
   (organisational rest rules, soft gaps, no Windows build yet).
7. **Ask (15 s).** Pilot with one team for one month; compare against the manual roster.

## 12. Change log (regenerated on each major update)

- 3.1.1 - Visual refresh (no scheduling or data changes). New light theme (mist-blue page gradient, ink-teal sidebar with an amber active marker, white surfaces) and matching dark theme. **Colour roles for buttons**, each with hover, pressed, focus and disabled shades: teal = primary / secondary (Generate Roster, New Roster, Change file, Edit selected), indigo = information (View Monthly Report, What-if, Coverage details), emerald = finish (Export, Download Excel), amber = caution (Regenerate, Leave), coral = problems (Diagnostics). Soft tints fill with the solid colour on hover. KPI cards carry a coloured left accent by meaning; Saved / Unsaved / Modified badge uses emerald / amber / indigo; a 3 px **shift arc** (S1 sky, S2 amber, S3 violet) under the top bar; table headers, tabs, menus, checkboxes, scrollbars and the progress bar restyled. Monthly Roster gains a colour legend (S1 General, S2 Evening, S3 Night, Weekly off, Leave) that uses the grid's own cell colours. Colours live in `shiftsync/ui/theme.py` (`Role`, `roles()`, `Tokens.arc`).

- 3.1.0 - Roster lifecycle and Monthly Report. The dashboard adapts to the state (no roster / imported / generated / saved roster opened) and shows only the controls that apply. **New Roster** menu (Next Month, Different Month, New Excel File, Regenerate Current Month); Regenerate keeps valid approved changes, Undo restores the previous roster, and a failed run leaves the roster on screen. A save / export / continue / cancel dialog protects unsaved or modified rosters. **Saved rosters** (local JSON history, atomic writes, archive of replaced files, never replaced without confirmation) with Unsaved / Saved / Modified badge; saved months re-validate when opened and can be edited and exported. **Monthly Report** (shift, location, employee, weekly, compliance, previous-month comparison) in a maximised window with location / team / shift / week filters, automatic refresh after every change, incremental per-employee recomputation; **Export** menu (roster, analytical report, complete) with month-stamped filenames; report workbook without empty sheets. Fixes found by tests along the way: str-enums were stored as plain strings in saved files (types now round-trip and are asserted), the "ready" page index was swapped with the dashboard. Top-bar Download / Next month / New roster buttons were replaced by the menus above (6 GUI test assertions adapted for those intended changes). 248 tests in total.

- 3.0.0 - Decision-support release. Upload -> Generate -> Download with drag-and-drop, import summary and searchable validation report; Overview with drill-down KPIs, coverage heatmap, Smart Fix (deterministic, validator-verified), workload & fairness and What-if; Monthly Roster with multi-select, right-click quick edit, bulk edit, copy/paste, leave dialog with impact preview, Undo/Redo, filtered and report exports; leave handled in place (or team-only regeneration when the rules require it); manual overrides survive regeneration when still valid; one-click Next month; plain-language errors and a PII-free diagnostic log; Download button in the top bar; export writer ~20% faster (cached cell styles). 40 new tests (194 total). Fixed: style cache must be per workbook.

- 2.3.0 - Two-screen UI: only **Overview** and **Monthly Roster** in the navigation (Settings and Coverage reached by button). Overview fills the window with no vertical scrolling; import is one big **Choose workbook** button that opens the file dialog (template download, column mapping and validation-result panel removed from the main UI). Planned **Hours** per person (9.25 h/day plus the 0.5 h Saturday tail of Friday S2) in the dashboard, roster grid, inspector and export. Default weekend policy ROSTER_DATE with a 48 h weekly cap. 4 new tests (154 total).
- 2.2.0 - Per-person settings behind a button: **Leave & fixed shifts** opens Team, then Employee, then that person's fixed shift, start/end dates and planned leave dates (leave is shown as LV and never scheduled; changing anything marks the roster stale so it must be regenerated). **New roster** starts again from step 1 (asks first if the roster is unsaved; month and policy are kept). Column mapping is hidden by default (columns are auto-detected) and is shown by the **Column mapping...** button, or automatically when an import has errors. The exported Employees sheet now carries a Leave Dates column so leave round-trips. 10 new tests (150 total).
- 2.1.1 - **Fix: Generate crashed with "'str' object has no attribute 'value'" when the policy was chosen in the Settings page** (Qt returned plain strings for the enum choices; now converted back, with a regression test). Generate without a weekend policy now opens a chooser dialog instead of only an error. Formal light theme: navy sidebar, blue top bar, tinted status banners, navy table headers, soft-blue selection (dark theme unchanged).
- 2.1.0 - Phone Number column (import, template, exports, inspector); default pooling is now per team; Overview dashboard team filter with per-week shifts; 4 new tests (138 total).
- 2.0.0 - first complete release: round robin + CP-SAT, independent validator, weekend policy selection, history carry-forward,
  10-sheet export, light/dark UI, tests, benchmarks, docs.
