# ShiftSync 3.0 - enhancement report

Everything below was measured or counted in this repository (Linux, Python 3.13, 4 cores / 16 GiB). Where a target was missed it says so.

## 1. Drawbacks found in the baseline (v2.3.0)
- Fixing a shortage or entering leave meant leaving the grid: Leave = 4 dialogs + full regeneration; one shift override = 6 interactions + typing.
- No way to see *why* a number was what it was (KPI cards were static); no heatmap, only tables on a separate Coverage page.
- A refused/failed operation showed Python exception text; a missing column surfaced as `KeyError`.
- Imports showed a modal list of errors, not a searchable report; no import summary.
- No undo; manual overrides were lost on regeneration; every change regenerated the whole roster.
- Export writer created a new style object for every cell (slow); top bar had 7 buttons that clipped at 1366 px.
- Documentation drift: window title still said "ShiftSync 2.0".

## 2. Implemented (all tested)
| Area | What |
|---|---|
| Workflow | Upload (button or drag-and-drop) -> Generate -> Download; Download button in the top bar + Ctrl+S; stays on Overview after Generate |
| Import | Summary line (records / valid / invalid / duplicate / locations / teams / restricted), searchable Validation report with row, column, reason, recommended fix; nothing dropped silently |
| Overview | 9 KPI cards, 7 with drill-down tables (employees, teams, leave, unassigned, coverage, understaffed, policy findings); coverage heatmap; Smart Fix; workload & fairness; What-if |
| Heatmap | pool x shift x week/date; green/yellow/red/blue/grey **with text**; adjustable thresholds; click shows required, assigned, difference, eligible people, recommended fix; "cannot be evaluated" when no requirement exists |
| Smart Fix | deterministic; each proposal verified by the independent validator (zero hard errors, shortage strictly lower); ranked by measurable keys; apply ticked / apply all compatible; skipped items counted |
| Roster | multi-select, right-click editor, bulk edit, Ctrl+C/V, Leave dialog (search, range, impact preview, replacements), Undo/Redo (50 steps), filters kept across edits, debounced search |
| Incremental | leave/edits applied in place; if the rules refuse, only the affected team is regenerated and every other employee is byte-identical; overrides re-applied when still valid, dropped ones reported |
| Next month | one click: history, employees, policy carried; expired leave dropped; month +1 |
| What-if | leave/unavailability, remove, add, move team/location, change targets, temporary shift; runs on a copy; comparison; explicit Apply (one undo step) |
| Exports | complete, filtered employees, workforce summary, coverage report, exceptions; atomic write + re-open verification |
| Errors | plain-language messages; `~/.shiftsync/diagnostics.log` stores exception type and code locations only (test proves no names/IDs) |
| Hours | one function feeds engine, validator, dashboard, grid and export; overnight half hour is inside the 9.25 h (regression tests) |

## 3. Architecture additions
`services/ops.py` (atomic edits, leave, incremental regeneration, comparison) - `services/insights.py` (import summary, heatmap, KPIs, Smart Fix, fairness) -
`services/whatif.py` - `services/errors.py` - `ui/widgets/insight_views.py`, `ui/widgets/ops_dialogs.py`. The engine, validator and rules are unchanged;
UI contains no scheduling rules. `Session` gained undo/redo snapshots (roster + employees + coverage) and an analytics cache cleared on every change.

## 4. Files
New: the six modules above, `tests/unit/test_insights.py`, `tests/gui/test_gui_v3.py`, this report.
Modified: `excel/writer.py`, `services/{session,generate,export}.py`, `ui/{main_window}.py`, `ui/pages/{overview,roster_page}.py`, `ui/widgets/cards.py`,
`ui/workers/workers.py`, `benchmarks/run_benchmarks.py`, `README.md`, `docs/*`, `tests/gui/test_gui.py` (see section 8).

## 5. Interaction counts (counted from the UI, v2.3.0 -> v3.0.0)
| Task | Before | After |
|---|---:|---:|
| Standard roster (choose, generate, download) | 3 | 3 (drag-and-drop replaces the picker; Download reachable from any screen) |
| Leave for one person | ~8 (4 dialogs, then full regenerate) | 2 (right-click, Mark leave) - no regeneration |
| Change one shift | 6 + typing a reason | 2 (right-click, Set week to S2) |
| Open coverage analysis | 2 | 1 (heatmap tab) |
| Resolve shortages | manual per cell | 2 (Smart Fix tab, Apply all) |
| Prepare next month | ~6 | 1 (+ Generate) |

## 6. Performance (same synthetic data and script; before = v2.3.0 measured at the start of this session)
| Employees | Total before | Total after | Export before | Export after |
|---:|---:|---:|---:|---:|
| 100 | 0.89 s | 0.77 s | 0.84 s | 0.73 s |
| 1,000 | 8.89 s | 6.47 s | 8.48 s | 6.05 s |
| 5,000 | 42.23 s | 34.25 s | 40.22 s | 32.27 s |
| 10,000 | 86.09 s | 68.23 s | 81.72 s | 64.13 s |

Interactive (1,000 / 5,000 employees, real GUI models): dashboard team filter 39 / 9 ms, roster search 17 / 23 ms, roster team filter 34 / 29 ms.
Dashboard analytics (KPIs + heatmap + fairness) 0.11 s / 0.49 s / 0.88 s at 1k / 5k / 10k. In-place leave edit incl. full validation 0.12 s / 0.54 s / 1.02 s.
Team regeneration (only when the rules refuse an in-place edit) 8.3 s (100) to 19.7 s (10k): CP-SAT solver time, not overhead.

| Target | Result |
|---|---|
| Dashboard filter, employee search < 200 ms | **met** (9-39 ms) |
| Simple generation, 1,000 employees < 1 s | **met** (0.15 s) |
| End-to-end 1,000 employees < 5 s | **missed** (6.47 s) |
| End-to-end 10,000 employees < 30 s | **missed** (68.2 s) |
| Hard-rule violations in exports / silent exclusions / network use | **0** (validator gate; `test_offline`; invalid and inactive people are listed, never dropped) |

Why missed: openpyxl serialises ~380k cells for 1,000 people (Assignment Detail dominates). A micro-benchmark with XlsxWriter wrote the same sheet shape in 1.3 s versus ~5 s.
Recommended next step: port `excel/writer.py` to XlsxWriter (constant-memory); expected total for 1,000 about 3 s, for 10,000 about 25-30 s. Not done now because it
rewrites every sheet and needs a byte-for-byte compatibility pass.

## 7. Tests
Baseline before changes: 154 passed (73 s). After: **194 passed**, ruff and mypy clean. New tests cover: overnight / month-end hours, bulk edit atomicity, undo/redo and
cache invalidation, leave add/remove, Smart Fix verification (real shortage scenario) and multi-apply, leave impact, heatmap statuses, KPI drill-down, unassigned reasons,
fairness peers, incremental regeneration leaves other teams untouched, override retention, comparison, next month, selective/report exports, import summary, scale (100 / 1,000),
what-if (all scenario kinds, no mutation until apply), friendly errors and PII-free log, drag-and-drop, three-action flow, right-click edit, rejected edit changes nothing, copy/paste, leave dialog.
Bugs found by the suite while building: per-class style cache shared across workbooks (fixed: per workbook).

## 8. Existing tests changed (not weakened)
Intentional behaviour changes only: after Generate the app stays on Overview (3 tests now call `goto(1)` before reading the roster page); the three calendar KPI cards were replaced by
actionable cards, so calendar facts are asserted on the Month tab instead; roster search is debounced (2 tests wait for the 150 ms filter). Assertion strength is unchanged.

## 9. Remaining limitations
- Export speed targets (above). No Windows build or test was possible here; use the packaging steps in README section 10 and the UAT checklist.
- Validation issues are explained with a recommended fix but cannot be edited inside the app (per-person dates/shifts can, via Leave & fixed shifts); the Excel file must be corrected.
- Heatmap is per pool (team by default). In team-pooled mode the location appears in the cell detail (assigned by location), not as separate rows.
- Holidays: the data model has no holiday calendar, so none is evaluated. Weekends are always off by policy.
- Edits are weekly-shift granular (the rotation rules plan one shift per Monday-week); a single day can only be changed to leave.
- Undo history and snapshots are in memory only (the app is offline by design and never writes roster data to disk except the export you choose).
- Pools are regenerated one team at a time (sequentially); parallel pool solving is not implemented.
- Smart Fix moves a whole person-week; it never swaps two people and says so when a shortage is structural (fewer available people than total target).

## 10. Dependencies
Unchanged: PySide6, openpyxl, ortools, defusedxml, psutil (benchmarks). No new dependency; XlsxWriter is only a recommendation.

## 11. Run and package
`python -m shiftsync`. Checks: `ruff check . && mypy shiftsync && QT_QPA_PLATFORM=offscreen pytest tests -q`. Windows: on a Windows machine run
`pip install pyinstaller` then `pyinstaller packaging/shiftflow.spec --noconfirm` (one-folder build) and walk through docs/LICENSING_PACKAGING_UAT.md.

## 12. Rating (evidence-based, honest)
| Category | /5 | Evidence |
|---|---:|---|
| User friendliness | 4.4 | 3 actions, drill-downs, plain errors, keyboard access; not user-tested with first-time users, no 5-minute study |
| Minimal-click workflow | 4.7 | counts in section 5 |
| Scheduling accuracy | 4.6 | engine unchanged; every edit and Smart Fix re-validated independently; 194 tests |
| Performance | 3.6 | interactive targets met; two end-to-end export targets missed |
| Analytical capabilities | 4.5 | heatmap, drill-down, fairness, what-if; no holiday data |
| Data reliability | 4.6 | atomic writes, verification, undo, no silent exclusion, PII-free log |
| Code maintainability | 4.3 | layered, typed, no duplicated rules; large UI modules remain |
| Enterprise readiness | 3.8 | no Windows verification, no signing, no multi-user features |
| **Overall** | **4.3** | **Below the 4.8 target.** Closing the gap needs the XlsxWriter port, a Windows build + UAT, and a usability session |
