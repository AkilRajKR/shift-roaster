# ShiftFlow 3.4: task agents and the chat assistant

ShiftFlow 3.3 adds **three task agents** that do work a person would otherwise do by hand, and **one chat assistant** that
answers questions about the open roster and starts those tasks. A silent, captioned walkthrough video is in
`docs/video/ShiftFlow_Walkthrough.mp4` (section 7). For where the agents sit in the code, see `docs/ARCHITECTURE.md`.

## 1. What they are, and what they are not

They are **rule-based helpers, not an AI model.** ShiftFlow is offline by design (no AI, no network, no database, no telemetry;
`tests/integration/test_offline.py` enforces it), so these helpers are ordinary deterministic code. They read the roster that is
open, use the scheduling, validation and analytics code that already exists, and show every result in plain words. Consequences:

* Nothing leaves the computer. No employee data is sent anywhere.
* The same input always gives the same answer.
* An agent can never produce a roster the independent validator would refuse: every change goes through the same validated
  edit path as a manual edit, is one Undo step, and is committed only if it validates.
* The assistant never changes data by talking. A change starts only when the person presses a button.
* They say "I did not understand" rather than guess. Lines the Leave desk cannot read are listed, never dropped.

Where to find them: sidebar **Assistant** (Ctrl+J) opens a panel with the three agent buttons and the chat. The panel's
**Clear chat** button erases the conversation and brings the suggestions back; it never changes the roster.

How an agent runs, in every case:

```
person presses a button  ->  agent reads the open roster (services/agents.py, read-only)
        ->  shows what it understood / found, in plain words (ui/widgets/agent_dialogs.py)
        ->  person presses Apply / Start        <- the only moment anything can change
        ->  the same validated edit path as a manual edit (services/ops.py + scheduling/validator.py)
        ->  one Undo step, caches cleared, dashboard and Monthly Report refresh
```

## 2. At a glance

| | Manual work it replaces | What it needs to perform well | Work it enhances |
|---|---|---|---|
| **Leave desk** | Opening the Leave dialog once per person or date range: select the person, set From and To, preview, apply | Reads 200 request lines in under 0.3 s at 10,000 people; applies leave in one validated, undoable step; never loses a line | Leave entry: about 6 interactions per request become 3 for the whole list |
| **Pre-flight check** | Opening the report, the compliance section, the unassigned and understaffed drill-downs and the workload tab to decide whether a roster can go out | Answer in about a second even at 10,000 people; never start a search that takes minutes; every line computed from the roster | Review before export: about 6 views become 1 |
| **Month autopilot** | New Roster, generate, open the report to check, Export, choose a folder and name, Save to Saved rosters | Same rules and validator as a manual run; stops with a reason when the roster cannot pass; never overwrites a file or a saved roster | Month start: about 10 interactions become 2 to 3, with the same safeguards |
| **Chat assistant** | Navigating to the right screen to look up one fact or start one task | Reply instantly once warm; answer only from the open roster; offer buttons instead of acting | Look-ups and hand-offs without leaving the current screen |

Interaction counts are counted from the dialogs and menus in this version, not from a user study. Times are measured (section 6).

## 3. Agent 1: Leave desk

**Purpose.** Turn leave requests written the way people write them into one validated roster change.

**How it works** (`services/agents.py: parse_leave_requests`, `apply_leave_requests`; dialog in `ui/widgets/agent_dialogs.py`).
Paste one request per line. People are recognised by employee ID, full name, or a first name or surname that matches exactly one
person. Dates are recognised in these styles: `8-9 Dec`, `8 Dec to 12 Dec`, `28 Nov to 2 Dec`, `Dec 8-10`, `8th December`,
`2026-12-08`, `08/12/2026`, or just `8-9` for the month being planned. People and dates can come in either order, one line can
name several people (`8-9 Dec: Priya P and Meera A`), and one line can give each person their own dates
(`Ravi S 8 Dec, Priya P 15 Dec`). A line starting with `cancel`, `remove` or `revoke` removes leave instead.

**What it guarantees.**
* Every line is accounted for. A line it cannot use is listed with the reason and a suggestion: unknown person, more than one
  match (it lists the candidates), no date, an impossible date such as `31 Feb`, a date outside the month, or only weekend days.
* Weekend days and dates outside the month inside a usable line are skipped and named in the Notes column.
* **Preview impact** shows new shortages and possible cover before anything changes (the same analysis as the Leave dialog).
* **Apply** commits all understood requests together, validated, as one Undo step. If the hard rules refuse the in-place edit
  (for example a whole week off breaks rotation continuity) only the affected teams are recalculated, exactly like the normal
  leave behaviour. If that fails too, nothing is changed and the reasons are shown.

**Flow.**

```
paste text -> parse_leave_requests (people index + date reader)
           -> table: understood lines / unread lines with reasons / notes
           -> [Preview impact] leave_impact: new shortages + possible cover (nothing changes)
           -> [Apply] apply_leave_requests -> ops.apply_edit: in place, validated, all or nothing
                      -> refused by a hard rule? regenerate only the affected team(s), else change nothing and say why
```

**Performance it needs.** Parsing is linear in the number of lines and uses an index of IDs, names and name words, so 200 lines
parse in 0.03 s at 1,000 people and 0.19 s at 10,000. Applying runs in a background worker so the window stays responsive.

**Work it enhances.** Entering leave for several people with different dates goes from roughly six interactions per request
(Leave..., pick the person, From, To, Preview, Apply) to three for the whole list (open Leave desk, paste, Apply).

## 4. Agent 2: Pre-flight check

**Purpose.** Answer "is this roster ready to send out, and what still needs a person?" the way a careful manager would.

**How it works** (`services/agents.py: preflight`). It reads the roster, the independent validation report, the dashboard
figures and the workload comparison, and returns a verdict (**ready**, **ready with items to look at**, **blocked**) and a list of
checks. Each check is plain language, has a level (blocks export, look at, note, fine) and, where a person has to act, a button:

* hard-rule violations (blocks export) and a roster that is out of date with the settings (blocks export; button: Regenerate)
* employees without any working day, with the reason for each
* understaffed shift-days (button: open Smart Fix)
* rotation notes (soft preferences that do not block export)
* workload differences among comparable peers (people with leave, fixed shifts or part-month dates are explained, not compared)
* whether the roster is saved (button: Save to Saved rosters)

**What it guarantees.** It is read-only. Every number comes from the roster. It does **not** run Smart Fix itself: Smart Fix
validates the whole roster once per candidate, which takes minutes at 10,000 people. If Smart Fix has not been run it says so and
offers the button; once the tab has run it reports the real result. (An earlier build of this agent did run it and took 17.6 s at
1,000 and 184 s at 10,000 people; the regression test `test_agents_never_run_the_heavy_smart_fix_search` now prevents that.)

**Flow.**

```
[Pre-flight check] -> background worker: validator report + cached KPIs + cached fairness + cached Smart Fix (if already run)
                   -> verdict + one line per check, each with a button only when a person must act
                   -> Regenerate / Open Smart Fix / Save / See details (each is an ordinary app action)
```

**Performance it needs.** About a second at 10,000 people, because it runs in a background worker and warms the caches the
assistant and the dashboard reuse. Measured: 0.08 s at 1,000, 0.94 s at 10,000.

**Work it enhances.** Review before export: from about six views (report, compliance, unassigned, understaffed, workload,
save state) to one dialog.

## 5. Agent 3: Month autopilot

**Purpose.** Prepare the next month in one action.

**How it works** (`MainWindow.run_autopilot` and `_autopilot_continue`; helpers in `services/agents.py`). The dialog lists the
steps, asks for the export folder and two options, and starts only when you press **Start autopilot**:

1. Carry employees, rules and rotation history forward to the next month (expired leave is dropped).
2. Generate the roster with the independent validator.
3. Run the pre-flight check.
4. Save to Saved rosters (a different saved roster of that month is never replaced; it is reported instead).
5. Export the complete roster and report workbook to the folder, named with the month, e.g.
   `ShiftFlow_Roster_and_Report_2027_01.xlsx`. An existing file is never overwritten; the new file gets `(2)`.

**What it guarantees.** It uses the same code as New Roster, Generate, Save and Export, so the same safeguards apply: the
unsaved-roster prompt appears before the current month is replaced; a failed generation keeps the roster on screen and the
autopilot stops; a blocked pre-flight stops it and opens the checklist; staffing targets that are not fully met must be
acknowledged before export, exactly as for a manual export. A summary says what was saved and exported and offers Open folder.

**Flow.**

```
[Month autopilot] -> dialog: steps, folder -> [Start autopilot]
  next month (carry forward) -> generate + validate -> pre-flight -> blocked? stop and open the checklist
  -> save to Saved rosters -> export complete workbook (never overwrites) -> summary + Open folder
```

**Performance it needs.** It adds no work of its own: its time is generation plus export. At 1,000 employees generation takes
about 0.2 s (no targets) and the workbook export is the largest cost (docs/BENCHMARKS.md); everything runs in background workers.

**Work it enhances.** Month start: from about ten interactions (New Roster, Next Month, confirm, open the report to check,
Export, Complete workbook, choose folder and name, Save to Saved rosters) to two or three (Month autopilot, Start autopilot, and
the folder if you want another one).

## 6. The chat assistant

**Purpose.** Look things up and start tasks without leaving the screen you are on.

**What it understands** (`services/assistant.py`). It matches your words against a fixed set of topics and answers from the open
roster. It is not a language model, so it works best with short, direct phrasing:

* Questions: who is on leave, who has no shift, which shifts are short, coverage, how many hours, how many employees, nights.
* A person: `show Ravi S`, or an employee ID, gives their week-by-week shifts, working days, planned hours, night days, leave
  days and weekly offs.
* Leave in words: `Ravi S 8-9 Dec leave`. It reads it with the Leave desk parser, lists what it understood and what it could not,
  shows the coverage impact (up to 150 employees; for larger rosters it points to Preview impact in the Leave desk because the
  analysis takes seconds), and offers an **Apply** button.
* Tasks: check the roster, next month / autopilot, export (roster, report or both), save, regenerate, Smart Fix.
* How-to answers with a button: import, generate, undo, leave, report, saved rosters, settings, theme.
* Anything else: "I did not understand", plus things to try. It never invents an answer.

**Clear chat.** The **Clear chat** button in the panel header erases the transcript and shows the suggestion chips again. It is
disabled while the transcript is empty and never touches the roster, Undo history or saved rosters.

**Flow.**

```
typed text -> Assistant.reply (services/assistant.py): keyword topics, person lookup, leave parser
           -> answer from cached_kpis / cached_fairness / the roster cells (same numbers as the dashboard)
           -> optional action buttons (Apply leave, Check roster, Export, ...) -> normal app actions
```

**What it guarantees.** Typing never changes data. Every change is a button the person presses, and runs through the normal
validated path with Undo. Replies come from the same figures as the dashboard, so they cannot disagree with it.

**Performance it needs.** Instant once warm. The first answer in a session computes the dashboard figures once and caches them;
any edit clears the cache. Measured first answer: 0.04 s at 1,000 people and **0.55 s at 10,000 people** (above the 0.2 s target
for the very first question; it is instant afterwards, and running the pre-flight check warms it).

**Work it enhances.** Lookups and hand-offs: one typed question instead of choosing a screen, a tab and a card.

### Measured performance (this repository, Linux, 4 cores; `python benchmarks/bench_agents.py 1000 10000`)

| Step | 1,000 employees | 10,000 employees |
|---|---|---|
| Generate the roster (no head-count targets) | 0.17 s | 1.80 s |
| Leave desk: read 200 lines | 0.03 s | 0.19 s |
| Leave desk: apply 1 person (validated, in place) | 0.15 s | 1.52 s |
| Leave desk: apply 200 requests as one step | 0.16 s | 1.45 s |
| Pre-flight check, first run | 0.08 s | 0.94 s |
| Pre-flight check, repeated | under 0.001 s | under 0.001 s |
| Assistant, first answer of the session | 0.04 s | 0.55 s |
| Assistant, later answers | under 0.001 s | under 0.001 s |

The benchmark uses teams of ten without head-count targets. With targets the solver searches for the best balance and generation
takes much longer (200 employees with targets took 24 s here); that is the solver's cost, not the agents'. The earlier note about
Smart Fix applies: its search is not part of any agent.

## 7. Walkthrough video (silent)

* `docs/video/ShiftFlow_Walkthrough.mp4`: a **silent** screen walkthrough, 1920×1080, with a caption under every scene. Each scene is
  held about 0.4 s per caption word (at least 5 s) so it can be read without sound. The captions are burnt into the picture, so
  there is no separate subtitle file (a same-named `.srt` would be drawn on top of them); `CAPTIONS.txt` lists them as text.
* Every screen is the real application driven offscreen with the sample workbook template; nothing is mocked up. The leave
  requests, Smart Fix apply, pre-flight result and autopilot run in the video really happened (the autopilot exported a real workbook).
* Scenes: title, choose workbook, import summary, Overview, coverage heatmap, Monthly Roster, assistant, chat, Clear chat, Leave desk,
  impact preview, leave applied, Smart Fix (list, then applied), Pre-flight check, Month autopilot and its result, the visual
  Monthly Report, dark theme, closing card.
* Rebuild: `QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.2 python docs/video/build_video.py` (needs PySide6, Pillow and ffmpeg).
  Edit the caption text in that script and re-run to change the wording or timing.

## 8. Tests

* `tests/unit/test_agents.py` (30 tests): every date and name format, per-person dates, removals, unreadable lines accounted
  for, weekends and out-of-month days, IDs with digits not read as days, year boundary, 10,000-person parse time, one undoable
  step, whole-week fallback, nothing-to-apply, pre-flight verdicts, stale roster, cache invalidation after edits, file-name
  uniqueness, autopilot steps, assistant answers from the roster, "typing changes nothing", fallbacks, reply speed, and the
  Smart Fix regression above.
* `tests/gui/test_gui_agents.py` (8 tests): panel open/close and state-aware buttons, chat answers and buttons that run real
  actions, Leave desk end to end, typed sentence then Apply, Clear chat, Pre-flight dialog action, and the **autopilot end to end** (next month
  generated, saved to Saved rosters, complete workbook written to a folder with the right name) and its cancel path.

## 9. Limits and next steps

* The assistant is keyword-based. It handles the topics above and says so when it does not understand; free-form conversation
  is out of scope for an offline, no-AI product.
* Leave desk understands English dates and day-first numeric dates (`08/12/2026` is 8 December). Other languages are not read.
* The first assistant answer on a 10,000-person roster takes 0.55 s on the GUI thread.
* Smart Fix itself still takes minutes at 10,000 people; it runs only from its own tab.
* Not tested on Windows.
