# ShiftFlow 3.4: the modules and functions that matter most

Read `docs/ARCHITECTURE.md` first for the layers. This page names the parts that carry the application, what each one is
responsible for, and what would go wrong without it. Everything is under `shiftsync/`.

## The ten that carry the application

| # | Module and function | Role | Without it |
|---|---|---|---|
| 1 | `domain/roster.py` **`Roster`** | The one immutable result: employees, dates, a code for every person on every day, overrides and solver info. Dashboard, grid, report and export all read it | Each screen would keep its own numbers and they would disagree |
| 2 | `scheduling/validator.py` **`validate_roster`** | The independent referee. Reads only cell values and checks every hard rule. Runs after generation, after every edit and before every export | A faulty engine or edit could reach an exported file |
| 3 | `services/generate.py` **`generate_roster`** | The one entry point that makes a roster: policy check, choose engine, validate, return `GenerationResult` | Engines and UI would have to be wired together everywhere |
| 4 | `scheduling/rotation.py` **`round_robin`** | Algorithm A. Deterministic S1 to S2 to S3 rotation, evenly split inside each team, continuing from last month's history | Simple cases would pay the cost of the solver |
| 5 | `scheduling/optimization.py` **`solve_group`** | Algorithm B. One CP-SAT model per team for targets, restrictions and fixed shifts. Hard rules are constraints; targets are soft | Anything beyond the simple case could not be scheduled |
| 6 | `services/session.py` **`Session`** | The application state: imported data, working roster, Undo/Redo, caches, save state. The UI talks to this and nothing else | No single place to keep edits, caches and refresh consistent |
| 7 | `services/ops.py` **`apply_edit`, `apply_leave`, `regenerate_affected`** | Edits and leave, validated together, all or nothing. Leave goes in place; if refused, only the affected team is rescheduled | Every manual change would risk breaking a rule or regenerating everything |
| 8 | `services/insights.py` **`kpis`, `heatmap`, `smart_fix`, `apply_recommendations`** | Dashboard figures with drill-downs, coverage cells, and verified shortage fixes | The Overview would show no actionable information |
| 9 | `services/report.py` **`build_report`, `build_visual`** | One calculation for the Monthly Report: tables for Excel and chart data for the window | The report and the workbook would be calculated twice and could differ |
| 10 | `excel/reader.py` **`import_workbook`** and `excel/writer.py` **`build_workbook`** | The two doors: a secure, column-detecting import and a formatted export that is re-opened and checked | Bad files could crash or corrupt; exports could be wrong |

## Supporting parts, by job

**Getting data in**
* `excel/safety.py: check_workbook_file` refuses macros, external links and malformed or oversized ZIPs before any parsing.
* `excel/normalizer.py: detect_mapping`, `parse_date`, `parse_shift_list` recognise columns, dates and shifts in flexible formats.
* `services/repair.py: fix_import` merges repeats, renumbers conflicting IDs and sets unusable rows aside, never silently.

**Time and hours**
* `scheduling/calendar_utils.py: month_info` builds the month and its Monday-to-Sunday weeks, including partial weeks.
* `domain/shift.py: nominal_hours`, `elapsed_hours`, `interval_for` define a shift as 9.25 h; the 30 minutes after midnight on a
  Friday S2 are inside that figure, not extra.
* `scheduling/allocation.py: balanced_counts`, `fill_by_targets` decide how many people go on each shift.

**Keeping the user informed**
* `services/analytics.py` holds the shared aggregates (totals, coverage rows, weekly distribution) used by the dashboard,
  the report and the agents, so there is one definition of each number.
* `services/errors.py: friendly` turns an exception into one plain sentence; `log_exception` writes a log without employee data.
* `scheduling/diagnostics.py` explains infeasibility and policy conflicts before and after solving.

**Agents and assistant**
* `services/agents.py: parse_leave_requests` reads leave written in words; `apply_leave_requests` applies it as one step;
  `preflight` builds the readiness checklist; `cached_kpis`, `cached_fairness`, `cached_fixes` share results without recomputing.
* `services/assistant.py: Assistant.reply` matches keywords, answers from the roster and offers action buttons.

**Saving and exporting**
* `services/history_store.py: HistoryStore` saves one JSON file per month atomically and archives earlier versions.
* `services/serialize.py` encodes the roster as whitelisted JSON (no pickle, nothing executable).
* `services/export.py: export_monthly` and `export_roster` validate, write to a temp file, replace atomically, then re-read the file.
* `excel/report_writer.py: build_report_workbook` writes the report sheets from the same `Report` the window uses.

**The window**
* `ui/main_window.py: MainWindow` owns the pages and `start_background`, which runs one worker job at a time.
* `ui/workers/workers.py: CallWorker`, `GenerateWorker`, `ImportWorker`, `ExportWorker` keep the window responsive.
* `ui/models/roster_model.py: RosterTableModel` is a virtual table, so thousands of rows cost no extra widgets.
* `ui/widgets/report_dialog.py: ReportDialog` and `report_charts.py` draw the Monthly Report; `insight_views.py: SmartFixView`,
  `HeatmapView` and `FairnessView` draw the Overview tabs; `assistant_panel.py: AssistantPanel` is the chat.
* `ui/theme.py: qss`, `roles` give every button, tab and card its colours in light and dark.

## Rules the code enforces (so you can trust the output)

1. Every roster is checked by an independent validator; a roster with a hard-rule violation cannot be exported.
2. Nobody is silently excluded: unusable rows, unassigned people and unreadable leave lines are always listed.
3. Every manual change is validated first, applies all-or-nothing, and is one Undo step.
4. Agents and the assistant never run Smart Fix themselves (it takes minutes at 10,000 people) and never change data without a button.
5. Nothing leaves the computer; the input workbook is never modified; exports never overwrite without asking.
6. Cross-thread signals use bound `@Slot` methods, not lambdas.
