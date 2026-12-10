# ShiftFlow 3.4: architecture and backend functions

ShiftFlow (package `shiftsync`) is an offline desktop application: Python 3.12+, PySide6 for the window, OR-Tools CP-SAT for the
solver, openpyxl for Excel. There is no network, database, telemetry, login or AI model. `tests/integration/test_offline.py`
enforces it. The uploaded `.xlsx` is the only input; exported `.xlsx` files are the only output; the only thing kept between runs
is the optional **Saved rosters** folder (`~/.shiftsync/history`, or `$SHIFTSYNC_HOME`).

## 1. Layers

Dependencies point one way, from the bottom of this picture upwards. A layer never imports from a layer above it.

```
 ui         windows, pages, dialogs, charts, background workers      (no scheduling rules)
 services   session state, generate, edit, analytics, report, agents, export, history
 excel      secure workbook reader, normaliser, roster and report writers
 scheduling calendar, allocation, rotation (Algorithm A), CP-SAT (Algorithm B), validator
 domain     Employee, Shift, Roster, policies           (plain, immutable value objects)
```

Two rules protect correctness:

* **The validator is independent of the solver.** `scheduling/validator.py` never imports solver code. Every roster, whichever
  engine made it, is checked by it before it is shown or exported.
* **One source of truth.** The canonical `Roster` object (`domain/roster.py`) is what the dashboard, the roster grid, the report and
  the Excel export all read. Nothing keeps a second copy of the numbers.

## 2. Folder map

| Folder | What lives there |
|---|---|
| `shiftsync/domain/` | `employee.py` Employee and leave-range helpers; `shift.py` the three shifts, real work intervals and hours; `policies.py` weekend/Friday/rotation policy, coverage rules, rotation history; `roster.py` the immutable `Roster`, groups and overrides |
| `shiftsync/scheduling/` | `calendar_utils.py` months and Monday-weeks; `allocation.py` head-count split; `rotation.py` Algorithm A; `optimization.py` Algorithm B (CP-SAT); `builder.py` weekly shift to daily codes; `validator.py` the independent checker; `diagnostics.py` issue records |
| `shiftsync/excel/` | `reader.py` + `normalizer.py` secure import and column detection; `safety.py` untrusted-file checks; `writer.py` roster workbook; `report_writer.py` report workbook; `template.py` sample/template workbook |
| `shiftsync/services/` | `session.py` the application state; `generate.py` generation; `ops.py` edits, leave, incremental regeneration; `insights.py` Smart Fix, heatmap, KPIs, fairness; `analytics.py` shared aggregates; `report.py` Monthly Report; `agents.py` + `assistant.py` the agents; `repair.py` one-click import repair; `export.py`; `history_store.py` + `serialize.py` Saved rosters; `whatif.py`; `errors.py` |
| `shiftsync/ui/` | `main_window.py` window and background-job orchestration; `pages/` Overview, Monthly Roster, Settings; `widgets/` dialogs, report window and charts; `models/roster_model.py` the virtual grid; `workers/` Qt worker threads; `theme.py` colours and style; `icons.py` the logo and icons |
| `tests/` | `unit/`, `integration/`, `property/`, `gui/` (offscreen Qt) |

## 3. The main data path

```
 workbook.xlsx
    |  excel.reader.import_workbook          secure read, column detection, row-by-row validation
    v
 ImportResult (employees, policy, coverage rules, history, issues)
    |  services.repair.fix_import            optional: merge repeats, renumber conflicting IDs, set unusable rows aside
    v
 Session.load_import
    |  services.generate.generate_roster     policy check -> engine -> independent validation
    |      Algorithm A  scheduling.rotation.round_robin      simple balanced case, deterministic
    |      Algorithm B  scheduling.optimization.solve_group  targets / restrictions / fixed shifts, per team, CP-SAT
    |      scheduling.validator.validate_roster              ALWAYS runs last; can send the case to B if A failed it
    v
 Roster (immutable)  <---- Session.replace_roster (one Undo step) <---- every edit, leave, Smart Fix, what-if
    |
    +--> services.analytics / insights / report   dashboard, heatmap, Smart Fix, Monthly Report (cached per roster version)
    +--> ui.models.roster_model                    the Monthly Roster grid
    +--> services.export -> excel.writer           roster workbook; report_writer for the report; atomic write + re-read check
    +--> services.history_store                    Saved rosters (JSON, atomic write)
```

### Engines

* **Algorithm A, round robin** (`rotation.py`). Used when there are no head-count targets, restrictions or fixed shifts.
  Within a team people are sorted stably; person *i* starts on shift *i mod 3*; every Monday the shift moves S1 to S2 to S3.
  Team counts therefore never differ by more than one. History from the previous month sets the starting point.
* **Algorithm B, CP-SAT** (`optimization.py`). One independent model per team (or team and location). Hard rules are constraints;
  head-count targets and balance are soft objectives. If a team cannot be solved it re-solves with one rule family relaxed at a time
  (`diagnose_infeasible`) only to *name* the cause. It never relaxes a hard rule in the delivered roster.
* **Validator** (`validator.py`). Reads only the cell values and checks: valid codes, no duplicate or missing employees, one shift
  per week, minimum rest, weekly-hour cap, shift restrictions, employment dates, weekend and Friday-S2 policy, hard coverage
  minimum/maximum, rotation order and repeats, and that leave is respected.

## 4. Backend functions that matter most

| Area | Function | Why it matters |
|---|---|---|
| Import | `excel.reader.import_workbook` | Turns an untrusted workbook into employees, policy and rows with issues, none dropped silently |
| Import | `excel.safety.check_workbook_file` | Rejects macros, external links, oversized or malformed ZIPs before parsing |
| Import | `services.repair.fix_import` | The one-click repair behind "Fix all and Generate" |
| Generate | `services.generate.generate_roster` | The only place a roster is produced: policy check, engine, validation |
| Generate | `scheduling.rotation.round_robin` / `optimization.solve_group` | The two engines |
| Validate | `scheduling.validator.validate_roster` | The independent referee for every roster, every edit and every export |
| Hours | `domain.shift.elapsed_hours`, `nominal_hours` | One definition of shift length (9.25 h; the 30 minutes after midnight on a Friday S2 are inside it) |
| Edit | `services.ops.apply_edit` / `apply_changes` | All edits validated together, all or nothing |
| Leave | `services.ops.apply_leave`, `regenerate_affected` | Leave in place; if refused, only the affected team is rescheduled |
| State | `services.session.Session` | Holds the working roster, Undo/Redo, caches, save state; the single object the UI talks to |
| Insights | `services.insights.smart_fix` / `apply_recommendations` | Verified fixes for short shifts; each is re-validated against the roster as it would be after the change |
| Insights | `services.insights.kpis`, `heatmap`, `fairness` | Dashboard numbers and drill-downs, all derived from the roster |
| Report | `services.report.build_report`, `build_visual` | One calculation: `build_report` makes the tables (also used for Excel), `build_visual` turns them into chart data |
| Agents | `services.agents.parse_leave_requests`, `apply_leave_requests`, `preflight` | Leave desk and Pre-flight check |
| Agents | `services.assistant.Assistant` | The rule-based chat |
| Export | `services.export.export_roster` / `export_monthly` | Validate, write atomically, re-open and check the file |
| History | `services.history_store.HistoryStore` | Saved rosters, one JSON file per month, never silently overwritten |

## 5. Caching and refresh

`Session` keeps a small cache (`"kpis"`, `"fairness"`, `"fix"`, the report) tied to the roster version. **Any** roster change
(edit, leave, Smart Fix, regenerate, undo, open a saved month) clears it, and the open windows then refresh themselves, so the
dashboard, the Monthly Report and the validation status always agree. The report keeps per-employee facts between edits
(`ReportMemo`) and recomputes only the employees whose cells changed.

## 6. Background work and the window

`ui/workers/workers.py` runs heavy work off the GUI thread: `ImportWorker`, `GenerateWorker`, `ExportWorker` and `CallWorker`
(any callable: analytics, Smart Fix, what-if, agents). `MainWindow.start_background(worker, on_done, message)` runs one job at a
time and shows a progress message; it returns False while busy. Signals connect to **bound `@Slot` methods, never lambdas**
(lambdas across threads crash Qt). A job that fails reports a plain-language message (`services.errors.friendly`) and leaves the
open roster untouched; a technical log without employee data goes to a local file.

## 7. The screens

* **Overview** (`ui/pages/overview.py`): the state-aware dashboard. No roster: choose a workbook. Imported: summary and Generate.
  Generated: KPI cards (each opens its drill-down) and four tabs: Charts, Coverage heatmap, Smart Fix, Workload and fairness.
  New Roster, Regenerate, View Monthly Report and Export are on the top bar.
* **Monthly Roster** (`ui/pages/roster_page.py`): a virtual table (`roster_model.py`), frozen name columns, filters, search,
  cell editing, bulk edit, leave, Undo/Redo, what-if and Download Excel.
* **Monthly Report** (`ui/widgets/report_dialog.py`): a maximised window of small charts (`report_charts.py`) with a verdict.
* **Assistant panel** (`ui/widgets/assistant_panel.py`): the three agents and the chat, with Clear chat.
* **Settings** opens from a button, not the sidebar.

## 8. Quality checks

`ruff check . && mypy shiftsync && QT_QPA_PLATFORM=offscreen pytest tests -q` (see README for the current test count).
GUI tests run offscreen. Excel files are opened again after export and compared with the roster.

## Web edition (3.5)
`shiftsync_web/` sits beside `shiftsync/ui` as a second front end over the same services layer: `server.py` (Flask routes) calls
`pipeline.py`, which drives `Session`, `generate_roster`, `insights`, `report.build_visual` and `export_monthly`. It adds no scheduling
rules and is stateless. See [WEB_EDITION.md](WEB_EDITION.md).
