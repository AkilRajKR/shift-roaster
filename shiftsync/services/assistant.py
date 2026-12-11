"""The ShiftFlow assistant: a rule-based, offline chat helper (3.3).

It is NOT an AI model. It matches what you type against a fixed set of topics, answers from the roster that is open right
now, and offers buttons for the things it cannot do by talking. Nothing is sent anywhere. Anything that changes the roster
is only a button: the assistant never edits data by itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import agents, analytics, insights


@dataclass(frozen=True)
class Action:
    label: str
    key: str  # executed by the main window; see MainWindow._assistant_do
    payload: object = None


@dataclass
class Reply:
    text: str
    actions: list[Action] = field(default_factory=list)


IMPACT_LIMIT = 150  # employees; the chat computes the leave impact itself only up to this size (validation cost)

HELP = ("I can answer questions about the open roster and start the things you would otherwise click through:\n"
        "- \"who is on leave\", \"who has no shift\", \"which shifts are short\", \"how many hours\", \"coverage\"\n"
        "- \"show Ravi\" or an employee ID for that person's week-by-week shifts and hours\n"
        "- \"Ravi S 8-9 Dec leave\" to add leave (I show the impact first)\n"
        "- \"check the roster\" for the pre-flight check, \"next month\" for the autopilot, \"export\", \"save\"\n"
        "- \"how do I ...\" for short how-tos (import, generate, undo, leave, report, saved rosters, settings)")

# topic -> (words that trigger it, answer, button)
HOWTO: list[tuple[str, tuple[str, ...], str, Action | None]] = [
    ("import", ("import", "upload", "excel file", "workbook", "choose file", "open file"),
     "Press Choose workbook (or drag the .xlsx onto the window). Columns are recognised automatically and the file is only "
     "read, never changed or uploaded.", Action("Choose workbook", "choose_file")),
    ("generate", ("generate", "create roster", "make roster", "build roster"),
     "Pick the month in the top bar and press Generate Roster. Shifts rotate S1, S2, S3 each week inside each team and an "
     "independent validator checks every rule before anything is shown.", Action("Generate roster", "generate")),
    ("undo", ("undo", "redo", "revert", "mistake"),
     "On the Monthly Roster press Undo (Ctrl+Z); Redo is Ctrl+Y. Every edit, leave, Smart Fix and regeneration can be undone.",
     Action("Open Monthly Roster", "goto_roster")),
    ("leave", ("add leave", "mark leave", "how do i leave", "vacation", "leave request"),
     "Quickest: type it here, for example \"Ravi S 8-9 Dec leave\", or open Leave desk and paste a list. You always see the "
     "coverage impact before it is applied, and Undo reverses it.", Action("Open Leave desk", "open_leave_desk")),
    ("report", ("monthly report", "report"),
     "View Monthly Report opens the full report: shifts, locations, employees, weeks, compliance and the comparison with last "
     "month. It refreshes by itself after every change.", Action("Open monthly report", "open_report")),
    ("saved", ("saved roster", "history", "previous month", "old roster"),
     "Saved rosters (top bar) reopens a month you saved. Exporting also saves. Opening one re-checks it with the validator.",
     None),
    ("settings", ("setting", "policy", "weekend", "rest hours", "weekly cap", "rotation rule"),
     "Settings holds the weekend policy, rest hours and weekly-hour cap. Changing them marks the roster stale; regenerate to "
     "apply.", Action("Open settings", "open_settings")),
    ("theme", ("dark", "light theme", "dark mode", "theme"),
     "The Dark / Light button at the bottom of the sidebar switches the theme.", Action("Switch theme", "toggle_theme")),
    ("export", ("how do i export", "how to export", "download"),
     "Export (top bar) offers the monthly roster, the analytical report, or both in one workbook. File names include the "
     "month, and nothing is overwritten without asking.", None),
]


def _has(t: str, *words: str) -> bool:
    return any(re.search(r"(?<![a-z])" + re.escape(w), t) for w in words)


class Assistant:
    def __init__(self, session) -> None:
        self.session = session

    # ------------------------------------------------------------ public
    def greeting(self) -> Reply:
        return Reply("Hi, I'm the ShiftFlow assistant. I work offline and I am not an AI model: I read your open roster and "
                     "start the actions below. Ask me anything about it, or press a button.\n\n" + self.next_steps_text(),
                     self.suggestions())

    def suggestions(self) -> list[Action]:
        s = self.session
        st = s.roster_state
        if st == "none":
            return [Action("Choose workbook", "choose_file"), Action("What can you do?", "help")]
        if st == "imported":
            return [Action("Generate roster", "generate"), Action("What can you do?", "help")]
        return [Action("Check the roster", "run_preflight"), Action("Add leave", "open_leave_desk"),
                Action("Month autopilot", "run_autopilot"), Action("Export workbook", "export_complete")]

    def next_steps_text(self) -> str:
        st = self.session.roster_state
        if st == "none":
            return "To start: choose your employee workbook."
        if st == "imported":
            n = len(self.session.imported.employees) if self.session.imported else 0
            return f"{n} employees are loaded. Next: generate the roster for the month in the top bar."
        return "A roster is open. A good next step is the pre-flight check."

    def reply(self, text: str) -> Reply:
        t = " ".join(text.lower().split())
        if not t:
            return Reply("Type a question, or press one of the buttons.", self.suggestions())
        s = self.session
        if re.fullmatch(r"(hi|hello|hey|help|\?|what can you do\??|menu|start)", t) or _has(t, "what can you do"):
            return Reply(HELP, self.suggestions())
        if re.fullmatch(r"(thanks|thank you|ok|okay|great|cool)[.! ]*", t):
            return Reply("You're welcome. Anything else?", self.suggestions())
        if _has(t, "autopilot", "next month", "following month", "prepare next", "month end"):
            if s.roster is None:
                return Reply("The autopilot starts from a roster. Generate this month first.", self.suggestions())
            return Reply("The autopilot will: " + "; ".join(x[0].lower() + x[1:] for x in agents.autopilot_steps(s)) + ".\n"
                         "You choose the folder and can cancel before anything changes.",
                         [Action("Run month autopilot", "run_autopilot"), Action("Only generate next month", "next_month")])
        if s.roster is None:
            for _topic, keys, ans, act in HOWTO:
                if _has(t, *keys):
                    return Reply(ans, [act] if act else self.suggestions())
            return Reply("There is no roster yet. " + self.next_steps_text(), self.suggestions())
        r = s.roster
        # --- leave typed in words: parse with the Leave Desk agent, show the impact, let the user press Apply
        if _has(t, "leave", "off on", "vacation", "absent", "holiday", "cancel", "remove") and re.search(r"\d", t):
            parse = agents.parse_leave_requests(text, r.employees, r.info.year, r.info.month)
            if parse.requests or parse.issues:
                return self._leave_reply(parse)
        if _has(t, "check", "ready", "preflight", "pre-flight", "review", "validate", "anything wrong", "problems", "issues"):
            return self._preflight_reply()
        if _has(t, "on leave", "who is off", "who's off", "leave list", "absent"):
            rows = agents.cached_kpis(s)["leave"].rows
            if not rows:
                return Reply("Nobody is on leave in " + f"{r.info.first:%B %Y}.", [Action("Add leave", "open_leave_desk")])
            lines = [f"{x[1]} ({x[0]}, {x[2]}): {x[4]} day(s)" for x in rows[:12]]
            more = f"\nand {len(rows) - 12} more." if len(rows) > 12 else ""
            return Reply(f"{len(rows)} employee(s) have leave in {r.info.first:%B %Y}:\n" + "\n".join(lines) + more,
                         [Action("Add leave", "open_leave_desk")])
        if _has(t, "no shift", "unassigned", "not assigned", "without shift", "idle"):
            rows = agents.cached_kpis(s)["unassigned"].rows
            if not rows:
                return Reply("Everyone has at least one working day.", self.suggestions())
            return Reply(f"{len(rows)} employee(s) have no working day:\n" + "\n".join(
                f"{x[1]} ({x[0]}, {x[2]}): {x[4]}" for x in rows[:12]), [Action("Open the report", "open_report")])
        if _has(t, "smart fix", "fix"):
            return Reply("Smart Fix lists verified ways to close staffing gaps. Each one is checked by the validator first.",
                         [Action("Open Smart Fix", "open_smartfix")])
        if _has(t, "short", "understaff", "gap", "shortage", "missing people", "not enough"):
            return self._short_reply()
        if _has(t, "coverage", "target", "staffing"):
            k = agents.cached_kpis(s)
            return Reply(f"Head-count coverage is {k['coverage'].value} ({k['required'].value} required / assigned); "
                         f"{k['under'].value} understaffed and {k['over'].value} overstaffed shift-day(s).",
                         [Action("Open Smart Fix", "open_smartfix")] if k["under"].rows else [])
        if _has(t, "hour", "workload", "overtime"):
            k = agents.cached_kpis(s)
            return Reply(f"Planned hours: {k['hours'].value} in total, {k['avg_hours'].value} on average per person, "
                         f"{k['nights'].value} night week(s). Every shift counts 9.25 h; the 30 minutes of a Friday evening "
                         "shift after midnight are inside those 9.25 h.", [Action("Open monthly report", "open_report")])
        if _has(t, "night"):
            k = agents.cached_kpis(s)
            return Reply(f"There are {k['nights'].value} night week(s) planned; shift days S1/S2/S3: {k['shifts'].value}.", [])
        if _has(t, "how many employee", "headcount", "head count", "how many people", "employees"):
            k = agents.cached_kpis(s)
            return Reply(f"{k['employees'].value} employees, {k['assigned'].value} assigned, {k['unassigned'].value} unassigned, "
                         f"{k['leave'].value} on leave, in {k['locations'].value} location(s).", [])
        if _has(t, "export", "download", "excel") and not _has(t, "how"):
            return Reply("Which one?", [Action("Complete workbook", "export_complete"), Action("Monthly roster", "export_roster"),
                                        Action("Analytical report", "export_report")])
        if _has(t, "save"):
            return Reply(f"The roster is {s.save_state.lower()}. Saving puts it in Saved rosters so you can reopen it later.",
                         [Action("Save to Saved rosters", "save")])
        if _has(t, "regenerate", "recalculate", "redo the roster"):
            return Reply("Regenerate recalculates this month from the current employees and settings; manual changes that "
                         "still follow the rules are kept and Undo restores the old roster.", [Action("Regenerate", "regenerate")])
        for _topic, keys, ans, act in HOWTO:
            if _has(t, *keys):
                return Reply(ans, [act] if act else self.suggestions())
        person = self._find_person(text)
        if person is not None:
            return Reply(person)
        return Reply("I did not understand that. I can answer questions about the open roster and start tasks; here are some "
                     "things to try:\n- who is on leave\n- which shifts are short\n- check the roster\n- Ravi S 8-9 Dec leave\n"
                     "- next month", self.suggestions())

    # ------------------------------------------------------------ pieces
    def _find_person(self, text: str) -> str | None:
        r = self.session.roster
        d = agents._Directory(r.employees)
        hits = d.find(text)
        if not hits:
            for w in re.findall(r"[A-Za-z0-9]{3,}", text):
                c = d.by_word.get(w.casefold())
                if c:
                    hits = [(0, 0, c, "word")]
                    break
        if not hits:
            return None
        cands = hits[0][2]
        if len(cands) == 1:
            return agents.employee_summary(r, cands[0])
        return ("More than one person matches: " + ", ".join(f"{c.name} ({c.employee_id})" for c in cands[:6])
                + ". Type the employee ID to see one of them.")

    def _leave_reply(self, parse: agents.LeaveParse) -> Reply:
        lines: list[str] = []
        for q in parse.requests[:6]:
            who = ", ".join(n for _i, n in q.employees[:3]) + (f" +{len(q.employees) - 3}" if len(q.employees) > 3 else "")
            days = f"{q.dates[0]:%d %b}" if len(q.dates) == 1 else f"{q.dates[0]:%d %b} to {q.dates[-1]:%d %b} ({len(q.dates)} days)"
            lines.append(f"{'Remove leave' if q.mode == 'remove' else 'Leave'}: {who}, {days}")
            lines += [f"  note: {n}" for n in q.notes[:2]]
        for i in parse.issues[:4]:
            lines.append(f"Could not use \"{i.text}\": {i.problem}")
        acts: list[Action] = []
        if parse.requests:
            add = [q for q in parse.requests if q.mode == "add"]
            if add and len(self.session.roster.employees) > IMPACT_LIMIT:
                lines.append("Impact: press Preview impact in the Leave desk (for a roster this size it takes a few seconds, "
                             "so I do not run it while you type).")
            elif add:
                try:
                    ids = sorted({e for q in add for e, _n in q.employees})
                    all_days = sorted({d for q in add for d in q.dates})
                    imp = insights.leave_impact(self.session.roster, ids, all_days)
                    if imp.errors:
                        lines.append("Impact: edited in place this would break a hard rule, so only the affected team would be "
                                     "recalculated.")
                    else:
                        lines.append(f"Impact: {len(imp.new_shortages)} new shortage(s)."
                                     + (f" Possible cover: {imp.replacements[0].name} to {imp.replacements[0].to_shift} "
                                        f"(week of {imp.replacements[0].monday:%d %b})." if imp.replacements else ""))
                except ValueError:
                    pass
            acts.append(Action(f"Apply {parse.day_count} leave day(s)", "apply_leave", parse))
        acts.append(Action("Open Leave desk", "open_leave_desk", parse))
        return Reply("\n".join(lines), acts)

    def _preflight_reply(self) -> Reply:
        pf = agents.preflight(self.session)
        lines = [pf.headline] + [f"{'x' if c.level == 'blocker' else '!' if c.level == 'attention' else '-' if c.level == 'info' else 'ok'} {c.title}"
                                  for c in pf.checks if c.level != "ok"]
        acts = [Action("Open the full check", "run_preflight")]
        if pf.verdict != "blocked":
            acts.append(Action("Export workbook", "export_complete"))
        return Reply("\n".join(lines), acts)

    def _short_reply(self) -> Reply:
        rows = agents.cached_kpis(self.session)["under"].rows
        if not rows:
            return Reply("No shift is below its staffing target.", [])
        lines = [f"{x[0]} / {x[1]} {x[2]} {x[3]}: needs {x[4]}, has {x[5]}" for x in rows[:6]]
        fixes = agents.cached_fixes(self.session)
        tail = ("\nOpen Smart Fix to see verified ways to close them." if fixes is None
                else f"\nSmart Fix has {len(fixes)} verified recommendation(s)." if fixes
                else "\nSmart Fix found no safe change within the rules.")
        return Reply(f"{len(rows)} understaffed shift-day(s):\n" + "\n".join(lines) + tail, [Action("Open Smart Fix", "open_smartfix")])


__all__ = ["Action", "Assistant", "Reply", "analytics"]
