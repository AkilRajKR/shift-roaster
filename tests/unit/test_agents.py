"""v3.3: the task agents (Leave desk, Pre-flight, Autopilot helpers) and the rule-based assistant."""
from __future__ import annotations

import time
from datetime import date

import pytest

from shiftsync.domain.employee import Employee
from shiftsync.services import agents
from shiftsync.services.assistant import Assistant
from tests.unit.test_lifecycle import generate, make_session

EMPS = [Employee("E001", "Ravi S", "T", "X"), Employee("E002", "Priya P", "T", "X"), Employee("E003", "Ravi K", "T", "X"),
        Employee("E004", "Meera A", "T", "Y")]


def parse(text, y=2026, m=12):
    return agents.parse_leave_requests(text, EMPS, y, m)


def only(p):
    assert len(p.requests) == 1, (p.requests, p.issues)
    return p.requests[0]


def days(r):
    return [d.day for d in r.dates]


@pytest.mark.parametrize("text,ids,dd", [
    ("Priya P 8-9 Dec", ["E002"], [8, 9]),
    ("E002 8 Dec to 10 Dec", ["E002"], [8, 9, 10]),
    ("E002 2026-12-08", ["E002"], [8]),
    ("E002 08/12/2026", ["E002"], [8]),
    ("E002 Dec 8-10", ["E002"], [8, 9, 10]),
    ("E002 on 8th December", ["E002"], [8]),
    ("E002 8, 9, 10", ["E002"], [8, 9, 10]),
    ("8-9 Dec: Priya P and Meera A", ["E002", "E004"], [8, 9]),
    ("e002, E004 15 Dec to 17 Dec", ["E002", "E004"], [15, 16, 17]),
    ("Meera 14 Dec", ["E004"], [14]),  # unique first name
])
def test_leave_formats_are_understood(text, ids, dd):
    r = only(parse(text))
    assert [e for e, _ in r.employees] == ids and days(r) == dd and r.mode == "add"


def test_per_person_dates_on_one_line_and_removals():
    p = parse("Ravi S 8 Dec, Priya P 15 Dec\ncancel leave E002 16 Dec")
    assert [(r.employees[0][0], days(r), r.mode) for r in p.requests] == [
        ("E001", [8], "add"), ("E002", [15], "add"), ("E002", [16], "remove")]


def test_nothing_is_dropped_silently():
    p = parse("Priya P Sat 5 Dec\nE002 31 Feb\nRavi 9 Dec\nE004 12 Jan\nfoo bar 9 Dec\nE002")
    assert not p.requests
    reasons = " | ".join(i.problem for i in p.issues)
    assert "weekly off" in reasons and "not a real date" in reasons and "More than one person" in reasons
    assert "outside December 2026" in reasons and "No employee recognised" in reasons and "No date found" in reasons
    assert len(p.issues) == 6  # every line is accounted for


def test_weekend_and_out_of_month_days_are_noted_not_hidden():
    r = only(parse("E002 4 Dec to 7 Dec"))  # Fri, Sat, Sun, Mon
    assert days(r) == [4, 7] and any("weekly off" in n for n in r.notes)


def test_ids_with_digits_are_not_read_as_days():
    r = only(parse("E002 9 Dec"))
    assert days(r) == [9]  # the 002 in the id is not a date


def test_year_boundary_and_other_months():
    # planning January 2027: "4 Jan" is that month; "30 Dec" is the month before and is reported as outside, with its year
    r = only(parse("E002 4-8 Jan", y=2027, m=1))
    assert [d.isoformat() for d in r.dates] == ["2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07", "2027-01-08"]
    p = parse("E002 30 Dec", y=2027, m=1)
    assert not p.requests and "30 Dec 2026 is outside January 2027" in p.issues[0].problem
    p = parse("E002 28 Jan", y=2026, m=12)  # a month after the roster month: next year, outside
    assert not p.requests and "28 Jan 2027 is outside December 2026" in p.issues[0].problem


def test_parse_is_fast_for_large_workforces():
    big = [Employee(f"EMP{i:05d}", f"Person {i} Name", "T", "X") for i in range(10_000)]
    text = "\n".join(f"EMP{i:05d} 8-9 Dec" for i in range(0, 10_000, 50)) + "\nPerson 77 Name 10 Dec"
    t0 = time.perf_counter()
    p = agents.parse_leave_requests(text, big, 2026, 12)
    assert time.perf_counter() - t0 < 2.0 and len(p.requests) == 201 and not p.issues


# ------------------------------------------------------------------ applying leave
def test_apply_leave_requests_is_one_undoable_step_and_validates(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    e = s.roster.employees
    p = agents.parse_leave_requests(f"{e[0].employee_id} 8-9 Dec\n{e[1].employee_id} 15 Dec", e, 2026, 12)
    undo_before = len(s._undo)
    out = agents.apply_leave_requests(s, p)
    assert out.ok and out.applied == 3
    assert len(s._undo) == undo_before + 1  # one step for the whole batch
    codes = s.roster.codes
    d = {x: i for i, x in enumerate(s.roster.dates)}
    assert codes[e[0].employee_id][d[date(2026, 12, 8)]] == "LV" and codes[e[1].employee_id][d[date(2026, 12, 15)]] == "LV"
    assert s.result.report.ok
    assert s.undo() and s.roster.codes[e[0].employee_id][d[date(2026, 12, 8)]] != "LV"


def test_remove_requests_restore_the_planned_shift(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    e = s.roster.employees[0]
    assert agents.apply_leave_requests(s, agents.parse_leave_requests(f"{e.employee_id} 9 Dec", [e], 2026, 12)).ok
    out = agents.apply_leave_requests(s, agents.parse_leave_requests(f"cancel leave {e.employee_id} 9 Dec", [e], 2026, 12))
    assert out.ok and "LV" not in s.roster.codes[e.employee_id]


def test_whole_week_leave_falls_back_to_team_recalculation(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    e = s.roster.employees[0]
    out = agents.apply_leave_requests(s, agents.parse_leave_requests(f"{e.employee_id} 7-11 Dec", [e], 2026, 12))
    assert out.ok and out.mode in ("in-place", "regenerated")
    assert s.result.report.ok


def test_nothing_to_apply(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    out = agents.apply_leave_requests(s, agents.parse_leave_requests("nonsense", s.roster.employees, 2026, 12))
    assert not out.ok and out.mode == "nothing"


# ------------------------------------------------------------------ pre-flight
def test_preflight_ready_and_cached_kpis(tmp_path):
    s = make_session(tmp_path)
    assert agents.preflight(s).verdict == "blocked"  # no roster yet
    generate(s)
    pf = agents.preflight(s)
    assert pf.verdict in ("ready", "attention") and pf.counts["blocker"] == 0
    assert {c.key for c in pf.checks} >= {"hard", "unassigned", "short", "fair", "save"}
    assert agents.cached_kpis(s) is agents.cached_kpis(s)  # computed once per roster version
    s.save_to_history()
    assert "save" not in {c.key for c in agents.preflight(s).checks}


def test_preflight_blocks_a_stale_roster_and_flags_unassigned(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    s.set_month(2027, 1)  # roster is now for another month than the settings
    pf = agents.preflight(s)
    assert pf.verdict == "blocked" and any(c.key == "stale" and c.action == "regenerate" for c in pf.checks)


def test_cache_follows_edits(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    k1 = agents.cached_kpis(s)
    e = s.roster.employees[0]
    assert agents.apply_leave_requests(s, agents.parse_leave_requests(f"{e.employee_id} 8 Dec", [e], 2026, 12)).ok
    assert agents.cached_kpis(s) is not k1  # the edit invalidated the cached figures


def test_unique_path_never_overwrites(tmp_path):
    (tmp_path / "a.xlsx").write_text("x")
    (tmp_path / "a (2).xlsx").write_text("x")
    assert agents.unique_path(tmp_path, "a.xlsx").name == "a (3).xlsx"
    assert agents.unique_path(tmp_path, "b.xlsx").name == "b.xlsx"


def test_autopilot_steps_name_the_next_month(tmp_path):
    s = make_session(tmp_path)
    assert agents.autopilot_steps(s) == []
    generate(s)
    steps = agents.autopilot_steps(s)
    assert "January 2027" in steps[0] and len(steps) == 5


# ------------------------------------------------------------------ assistant
def ask(bot, text):
    return bot.reply(text)


def test_assistant_answers_from_the_open_roster(tmp_path):
    s = make_session(tmp_path)
    bot = Assistant(s)
    assert "no roster" in ask(bot, "who is on leave").text.lower() or "Choose" in ask(bot, "hello").actions[0].label
    generate(s)
    e = s.roster.employees[0]
    assert "Nobody is on leave" in ask(bot, "who is on leave").text
    agents.apply_leave_requests(s, agents.parse_leave_requests(f"{e.employee_id} 8 Dec", [e], 2026, 12))
    r = ask(bot, "who is on leave")
    assert e.name in r.text and "1 employee" in r.text  # cache invalidated: the new leave is visible
    assert "planned hours" in ask(bot, "how many hours").text.lower()
    k = agents.cached_kpis(s)
    assert k["hours"].value in ask(bot, "how many hours").text
    person = ask(bot, f"show {e.employee_id}").text
    assert e.name in person and "planned hours" in person


def test_assistant_leave_sentences_offer_apply_not_apply_it(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    e = s.roster.employees[3]
    before = s.roster
    r = Assistant(s).reply(f"{e.employee_id} 8-9 Dec leave")
    assert any(a.key == "apply_leave" for a in r.actions) and "Impact" in r.text
    assert s.roster is before  # talking never changes data; only the button does


def test_assistant_actions_and_fallback(tmp_path):
    s = make_session(tmp_path)
    generate(s)
    bot = Assistant(s)
    keys = lambda t: {a.key for a in bot.reply(t).actions}  # noqa: E731
    assert "run_autopilot" in keys("next month") and "run_preflight" in keys("is the roster ready")
    assert {"export_complete", "export_roster", "export_report"} <= keys("export")
    assert "save" in keys("save it") and "open_smartfix" in keys("how do I fix shortages")
    r = bot.reply("zzz qqq")
    assert "did not understand" in r.text and r.actions
    assert bot.reply("").text and bot.greeting().text


def test_assistant_replies_are_fast_once_warm(tmp_path):
    s = make_session(tmp_path, n=40)
    generate(s)
    bot = Assistant(s)
    bot.reply("who is on leave")
    t0 = time.perf_counter()
    for q in ("coverage", "how many hours", "which shifts are short", "check the roster", "who has no shift"):
        bot.reply(q)
    assert (time.perf_counter() - t0) / 5 < 0.2


def test_agents_never_run_the_heavy_smart_fix_search(tmp_path, monkeypatch):
    """Smart Fix validates the whole roster once per candidate (minutes at 10,000 people): the pre-flight check and the chat
    must not trigger it, and must say so honestly when it has not been run."""
    from shiftsync.domain.policies import CoverageRule, CoverageTable
    from shiftsync.services import insights
    s = make_session(tmp_path)
    s.imported.coverage = CoverageTable((CoverageRule("Alpha", target=(5, 5, 5)),))  # more than the team can supply
    generate(s)
    assert agents.cached_kpis(s)["under"].rows, "the scenario must contain understaffed shifts"

    def boom(*a, **k):
        raise AssertionError("smart_fix must not run from an agent")
    monkeypatch.setattr(insights, "smart_fix", boom)
    pf = agents.preflight(s)
    short = next(c for c in pf.checks if c.key == "short")
    assert short.action == "smart_fix" and "has not been run yet" in short.detail
    reply = Assistant(s).reply("which shifts are short")
    assert "Open Smart Fix to see verified ways" in reply.text
    s._cache["fix"] = []  # once the tab has run it, the verdict can be specific
    assert "no safe change" in next(c for c in agents.preflight(s).checks if c.key == "short").detail
