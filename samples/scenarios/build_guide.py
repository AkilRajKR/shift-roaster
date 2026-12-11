"""Build docs/ShiftFlow_Scenario_Guide.pdf from the scenario definitions and the measured outcomes.

    python samples/scenarios/measure.py && python samples/scenarios/build_guide.py

Numbers in the guide come from outcomes.json (written by measure.py from the real engine); the short explanations
below are the only hand-written part and each describes what that run showed.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

import scenarios as sc  # noqa: E402

from shiftsync import __version__  # noqa: E402

OUT = json.loads((HERE / "outcomes.json").read_text())
esc = html.escape

# key -> (what this shows, where to look in the app)
NOTES: dict[str, tuple[str, str]] = {
    "01": ("Each team is split into three groups as equally as whole numbers allow, and every group moves one shift each week "
           "(S1 to S2 to S3 to S1). When a team does not divide by three, the smaller shift is not always the same one: it moves with "
           "the rotation, so everyone shares it. With no coverage targets the Understaffed and Overstaffed counts are only the "
           "mirror-image rounding gaps of that split (one place short on one shift, one extra on another).",
           "Overview > Charts (shift mix by week); Monthly Roster for each person's weeks."),
    "02": ("A team smaller than three people cannot cover all three shifts in any week. The single person still works one shift per "
           "week and it moves each week; the pair covers two shifts and the missing shift rotates; only the trio covers all three. "
           "No error is raised: the uncovered shifts are reported as shortages.",
           "Overview > Understaffed card (click it for team, date and shift)."),
    "03": ("The leave days appear as LV for that person and nobody is moved in automatically. Because the file contains leave, the "
           "constraint solver (CP-SAT) builds the roster; the other eleven keep one shift per week and the shifts stay balanced.",
           "Overview > On leave card; Monthly Roster, the LV cells."),
    "04": ("Leave is read in all three text formats (a single date, a range, a list with a range). On the Availability sheet only "
           "Approved Leave counts: the Pending and Rejected rows are ignored, so four people show leave, not six.",
           "Overview > On leave card (click it to see who)."),
    "05": ("People who cannot work in the month are listed, never dropped: whole-month leave, an inactive person, someone whose "
           "employment ended on 30 Nov and someone who starts in January are all counted as Unassigned. The other eight people are "
           "balanced across the three shifts. The verdict is 'attention' because of the unassigned count.",
           "Overview > Unassigned card (click it to see the reason for each person)."),
    "06": ("People with a Fixed Shift keep it every week (two on S1, one on S3, one on S2). The other eight rotate around them, "
           "so every shift still has the same head-count each week.",
           "Monthly Roster: filter a shift and compare the fixed people with the rest."),
    "07": ("Allowed Shifts lists are hard rules: nobody works outside their list (the independent check finds no violations). "
           "The solver still balances the team so each shift has the same head-count each week.",
           "Monthly Roster > click a person; Overview > Policy findings (should be 0)."),
    "08": ("The row whose Fixed Shift (S3) is not in its Allowed Shifts (S1,S2) contradicts itself, so it is set aside and listed "
           "with the row number and the reason instead of guessing which field is right. That person is not scheduled until the row "
           "is corrected in the Excel file; the other eight are scheduled.",
           "Import report tab (Fixed Shift is not in the allowed shifts)."),
    "09": ("A target of 4 per shift for twelve people is achievable, so every week has exactly 4 / 4 / 4 and there are no "
           "shortages. A Coverage sheet makes the constraint solver run.",
           "Overview > Coverage; the report grid is all green."),
    "10": ("Six people cannot fill twelve places. Shifts are filled in the order S1, S2, S3, so the night shift stays empty in every "
           "week while S1 and S2 are covered. The shortage is reported openly, not hidden.",
           "Overview > Understaffed card; report grid shows red."),
    "11": ("No roster is produced. A hard minimum of five people on S3 cannot be met by a team of three, and a hard limit is never "
           "relaxed. The message names the team and the cause.",
           "A plain message on the page; nothing to download."),
    "12": ("The default target (6/6/6) is met in the ordinary weeks and the week override (8/5/5 for the week of 14 Dec) is met "
           "exactly. The one-day override for 24 Dec (9/3/6) cannot be met in full because a person keeps one shift for the whole "
           "week, so the week of 21 Dec leans towards S1 and a few shift-days stay short. This is the slowest of the small files "
           "because the solver searches for the best compromise.",
           "Overview > Understaffed card; Coverage heatmap."),
    "13": ("The hard maximum of four per shift is never exceeded. With twelve people everybody must work somewhere, so each shift "
           "has four, one above the target of three: that surplus is shown as Overstaffed, not as an error.",
           "Overview > Overstaffed card."),
    "14": ("Each person's first shift of December follows the last shift in the Rotation History sheet (S3 then S1, S1 then S2, "
           "S2 then S3), so the rotation carries on across the month boundary.",
           "Monthly Roster, first days of the month; Rotation History sheet in the export."),
    "15": ("People are NA (not employed) before they join and after they leave, and are scheduled only for the days they are "
           "employed. The rest of the team stays balanced.",
           "Monthly Roster: NA cells at the start or end of a row."),
    "16": ("One click repairs this: identical repeated rows are merged into the first one, and a different person who re-uses a "
           "taken ID is kept and given a new unique ID. Nobody is lost, and every fix is listed.",
           "Import report tab (Fixed lines); the FIXED banner on the page."),
    "17": ("Five unusable rows (missing name, missing team, unreadable date, unknown shift, unreadable Active value) are set "
           "aside and each is listed with its row, column and reason. Nothing is guessed. The ten valid people are scheduled.",
           "Import report tab (Set aside lines)."),
    "18": ("All the differently named columns are recognised (Emp ID, Full Name, Team Name, City, Shifts Allowed, Fixed, Joining "
           "Date, Last Day, Status, Mobile, Leave). Phone numbers keep their exact text, including the leading 0. The person "
           "marked Inactive is not scheduled.",
           "Import report tab; the phone numbers in the export."),
    "19": ("Each city is its own pool (Chennai 7, Pune 5, Delhi 4), each balanced separately. Added together the team's weekly "
           "split is lumpy, which the report shows as shortages and surplus against the team-wide even split.",
           "Overview > Understaffed card; compare with 20."),
    "20": ("The same 16 people balanced as one team give a much more even weekly split than 19, with fewer shortage "
           "and surplus entries. The only change is the pool_by setting.",
           "Overview > Understaffed card; compare with 19."),
    "21": ("With a strict calendar weekend the Friday evening shift ends at 23:45, so no shift runs into Saturday and the Friday "
           "carry-over warning disappears. Friday S2 is shorter, so planned hours are a little lower than for the same team under "
           "the default policy (2,553 h for a plain 12-person team, as in scenario 09).",
           "Overview > Policy findings (no carry-over warning); Planned hours."),
    "22": ("With Friday exempt nobody works the Friday evening shift, so S2 is short on each Friday. That is a visible, deliberate "
           "gap, and the planned hours drop accordingly.",
           "Overview > Understaffed card (S2 on Fridays)."),
    "23": ("No roster is produced. A normal five-day week is 46.25 hours, which is above the 40-hour weekly limit, so every full "
           "week of every person breaks the hard rule. The independent check withholds the roster and the message names the rule.",
           "A plain message on the page; nothing to download."),
    "24A": ("With the default flexible fair rotation the solver keeps the shifts balanced even with a person on leave and a person "
            "fixed to nights: every week has an even head-count.",
            "Compare the weekly split with 24B."),
    "24B": ("Strict cycle keeps each person on the S1 to S2 to S3 cycle, which a leave and a fixed shift disturb, so the weekly "
            "split is less even and the report shows shortage and surplus entries that 24A does not.",
            "Overview > Understaffed card; compare with 24A."),
    "25A": ("Fourteen people against targets of three per shift leaves five extra people. With the default overflow shift S3 "
            "they are added to the night shift, so S3 is the heavy shift in the weeks shown.",
            "Overview > Overstaffed card; compare with 25B."),
    "25B": ("The same file with overflow_shift S2: the extra people are added to the evening shift instead, so S2 is the heavy "
            "shift.",
            "Overview > Overstaffed card; compare with 25A."),
    "26": ("A realistic mix: leave for five people, a fixed shift, an allowed-shift restriction and two Coverage rows, over 100 "
           "people in five teams and three cities. The solver meets every target (including Support 6/6/6 and Platform in "
           "Pune 2/2/2), shows leave as LV and still passes the independent check with no violations.",
           "Overview > Coverage 100%; Monthly Roster filters by team and location."),
    "27": ("1,000 people with no constraints use the fast rotation engine: the roster is produced in well under a second and the "
           "whole upload-to-roster run takes about a second. Every team of 100 splits 33 / 34 / 33 and the 34 moves each week.",
           "Overview and Monthly Roster stay responsive; try the search box."),
    "28": ("Formulas are never evaluated. The row whose name cell is a formula is set aside and listed; the other five people "
           "are scheduled.",
           "Import report tab (formula-based value)."),
    "29": ("The file is refused with a plain explanation of what was missing (no employee sheet, no employee-name column) "
           "instead of a technical error. Nothing is generated.",
           "A plain message on the page."),
    "30": ("This file is a real exported December roster. Used for January 2027, its Employees, Rotation History, Coverage and "
           "Policy sheets are read back and every person continues the rotation: the week that contains 1 January started on 28 "
           "December, so each person's first January shift equals their last December shift.",
           "Rotation History sheet; Monthly Roster, first days of January."),
    "31": ("The same file in five different months. The number of working days (and so the planned hours) follows the "
           "calendar: partial first and last weeks, a 28-day February that is exactly four weeks, a leap-year February and "
           "31-day months. Weekends are weekly off.",
           "Change the month on the first screen; Overview > Working days."),
    "32": ("Four of twelve people are on leave for the week of 14 Dec, so only eight are available for three shifts of four: "
           "the night shift is empty that week. Nobody is available to fill it, so it appears as a real shortage rather than "
           "being hidden.",
           "Overview > Understaffed card; the report grid shows the week in red or yellow."),
}


def note_for(key: str) -> tuple[str, str]:
    n = key.split("_")[0]
    return NOTES.get(n, ("", ""))


def outcome_kind(runs: list[dict[str, Any]]) -> tuple[str, str]:
    r = runs[0]["result"]
    if not r["generated"]:
        return "refused", "Refused with a reason"
    rep = r["repair"]
    if any(rep.values()):
        only_aside = rep["set_aside"] and not (rep["merged"] or rep["renumbered"])
        return "repaired", "Rows set aside, then generated" if only_aside else "Repaired, then generated"
    if r["verdict"] == "ok":
        return "ok", "Generated, no findings"
    return "attention", "Generated, items to look at"


def headline(s: sc.Scenario, runs: list[dict[str, Any]]) -> str:
    r = runs[0]["result"]
    if not r["generated"]:
        return esc(r["message"])
    if len(runs) > 1:
        days = ", ".join(str(x["result"]["working_days"]) for x in runs)
        return f"{len(runs)} months, working days {days}"
    bits = [f"{r['scheduled']} scheduled", f"engine {r['engine'].replace('_', '-')}"]
    if r["understaffed"] not in (None, "0"):
        bits.append(f"{r['understaffed']} short")
    if r["unassigned"] not in (None, "0"):
        bits.append(f"{r['unassigned']} unassigned")
    if r["on_leave"] not in (None, "0"):
        bits.append(f"{r['on_leave']} on leave")
    rep = r["repair"]
    if rep["merged"] or rep["renumbered"] or rep["set_aside"]:
        bits.append(f"{rep['merged']} merged, {rep['renumbered']} renumbered, {rep['set_aside']} set aside")
    return ", ".join(bits)


def split_table(r: dict[str, Any]) -> str:
    teams = r["split"]
    if not teams or not teams[0]["weeks"]:
        return ""
    shown = teams[:6]
    head = "".join(f"<th>Mon {esc(w['monday'][5:])}</th>" for w in shown[0]["weeks"])
    rows = []
    for t in shown:
        cells = []
        for w in t["weeks"]:
            extra = ""
            if w["LV"]:
                extra += f" <span class='x'>+{w['LV']} leave</span>"
            if w["NA"]:
                extra += f" <span class='x'>+{w['NA']} NA</span>"
            cells.append(f"<td><b>{w['S1']}</b> / <b>{w['S2']}</b> / <b>{w['S3']}</b>{extra}</td>")
        rows.append(f"<tr><td>{esc(t['team'])}</td><td class='n'>{t['people']}</td>{''.join(cells)}</tr>")
    more = f"<p class='small'>{len(teams) - 6} more teams show the same pattern.</p>" if len(teams) > 6 else ""
    return (f"<table class='split'><tr><th>Team</th><th>People</th>{head}</tr>{''.join(rows)}</table>"
            f"<p class='small'>People on S1 / S2 / S3 on the first three Mondays of the month.</p>{more}")


def month_table(s: sc.Scenario, runs: list[dict[str, Any]]) -> str:
    rows = []
    for x in runs:
        r = x["result"]
        rows.append(f"<tr><td>{esc(x['month'])}</td><td class='n'>{r['working_days']}</td><td class='n'>{esc(str(r['planned_hours']))}</td>"
                    f"<td class='n'>{r['understaffed']}</td><td class='n'>{esc(str(r['coverage']))}</td></tr>")
    return ("<table class='split'><tr><th>Month</th><th>Working days</th><th>Planned hours</th><th>Short shift-days</th>"
            f"<th>Coverage</th></tr>{''.join(rows)}</table>")


def card(i: int, s: sc.Scenario) -> str:
    runs = OUT[s.key]
    kind, label = outcome_kind(runs)
    r0 = runs[0]["result"]
    up = runs[0]["upload"]
    shows, look = note_for(s.key)
    months = ", ".join(f"{x['month']}" for x in runs)
    num = s.key.split("_")[0]
    if "refused" in up:
        upl = esc(up["refused"])
    else:
        upl = (f"{up['records']} records read, {up['valid']} valid, {up['invalid']} invalid, {up['duplicates']} duplicate, "
               f"{up['teams']} team(s), {up['locations']} location(s), {up['restricted']} with a restriction or leave")
    parts = [f"<section class='card {kind}'><div class='ch'><h3><span class='num'>{esc(num)}</span> {esc(s.title)}</h3>"
             f"<span class='tag {kind}'>{label}</span></div>",
             f"<p class='file'>{esc(s.filename)}</p>",
             "<table class='kv'>",
             f"<tr><th>Function</th><td>{esc(s.aspect)}</td></tr>",
             "<tr><th>Inputs</th><td><ul>" + "".join(f"<li>{esc(x)}</li>" for x in s.inputs) + "</ul>"
             f"<p class='small'>Read from the file: {upl}.</p></td></tr>",
             f"<tr><th>Month to choose</th><td>{esc(months)}</td></tr>"]
    if r0["generated"]:
        m = [f"engine {r0['engine'].replace('_', '-')} ({runs[0]['seconds']} s end to end)",
             f"{r0['hard_errors']} hard-rule violations", f"coverage {r0['coverage']}",
             f"planned hours {r0['planned_hours']}", f"{r0['working_days']} working days"]
        for lab, k in (("short shift-days", "understaffed"), ("surplus shift-days", "overstaffed"), ("unassigned", "unassigned"),
                       ("on leave", "on_leave")):
            m.append(f"{r0[k]} {lab}")
        parts.append(f"<tr><th>Outcome (measured)</th><td>{esc('; '.join(m))}"
                     + ("".join(f"<p class='fix'>{esc(f)}</p>" for f in r0["fixes"][:3]) if r0["fixes"] else "") + "</td></tr>")
    else:
        det = "".join(f"<li>{esc(d)}</li>" for d in r0["details"][:2])
        parts.append(f"<tr><th>Outcome (measured)</th><td><b>{esc(r0['message'])}</b><ul>{det}</ul></td></tr>")
    parts.append("</table>")
    if len(runs) > 1:
        parts.append(month_table(s, runs))
    elif r0["generated"]:
        parts.append(split_table(r0))
        cont = r0.get("continuity")
        if cont:
            smp = ", ".join(f"{c['id']}: {c['last_shift']} then {c['first_shift']}" for c in cont["sample"])
            parts.append(f"<p class='small'><b>Rotation continuity (measured):</b> {cont['followed_rotation']} of {cont['checked']} "
                         f"people start the month on the shift the rotation requires. Examples: {esc(smp)}.</p>")
        if r0.get("phones"):
            ph = ", ".join(f"{k}: {v}" for k, v in list(r0["phones"].items())[:3])
            parts.append(f"<p class='small'><b>Phone text kept exactly (measured):</b> {esc(ph)} ...</p>")
    parts.append(f"<p class='shows'><b>What this shows.</b> {esc(shows)}</p>")
    parts.append(f"<p class='small'><b>Where to look.</b> {esc(look)}</p></section>")
    return "".join(parts)


def summary_rows() -> str:
    rows = []
    for s in sc.SCENARIOS:
        kind, label = outcome_kind(OUT[s.key])
        rows.append(f"<tr><td class='n'>{esc(s.key.split('_')[0])}</td><td class='mono'>{esc(s.filename)}</td>"
                    f"<td>{esc(s.title)}</td><td><span class='tag {kind}'>{label}</span></td><td>{headline(s, OUT[s.key])}</td></tr>")
    return "".join(rows)


CSS = """
@page { size: A4; margin: 16mm 14mm 16mm 14mm; }
* { box-sizing: border-box; }
body { font: 10pt/1.45 'Segoe UI', 'Helvetica Neue', Arial, sans-serif; color: #14212b; margin: 0; }
h1 { font-size: 24pt; margin: 0 0 4pt; color: #0b5563; letter-spacing: -.3pt; }
h2 { font-size: 14pt; margin: 18pt 0 6pt; color: #0b5563; border-bottom: 1.5pt solid #0e7490; padding-bottom: 3pt; }
h3 { font-size: 11.5pt; margin: 0; color: #14212b; }
p { margin: 4pt 0; }
.lead { font-size: 11pt; color: #3a4b57; }
.small { font-size: 8.8pt; color: #4a5b67; }
.sum .mono { word-break: break-all; }
.sum .tag { white-space: normal; display: inline-block; line-height: 1.25; padding: 2pt 6pt; border-radius: 6pt; }
.mono, .file { font-family: Consolas, 'DejaVu Sans Mono', monospace; font-size: 8.6pt; color: #0b5563; }
.file { margin: 2pt 0 6pt; }
.band { height: 5pt; background: linear-gradient(90deg, #3b82c4, #e0a526, #7c5cc4); border-radius: 3pt; margin: 8pt 0 14pt; }
table { border-collapse: collapse; width: 100%; }
.sum { table-layout: fixed; }
.sum th, .sum td { border-bottom: .5pt solid #d6dee4; padding: 3pt 5pt; text-align: left; vertical-align: top; font-size: 8.4pt; }
.sum th { background: #0b5563; color: #fff; font-weight: 600; }
.sum tr { break-inside: avoid; }
.n { text-align: right; white-space: nowrap; }
.card { border: .8pt solid #cfd9df; border-left: 4pt solid #0e7490; border-radius: 4pt; padding: 8pt 10pt; margin: 0 0 10pt; break-inside: avoid; }
.card.ok { border-left-color: #1c8a5a; } .card.attention { border-left-color: #d29a1c; }
.card.repaired { border-left-color: #5b5fc7; } .card.refused { border-left-color: #c0392b; }
.ch { display: flex; justify-content: space-between; align-items: baseline; gap: 8pt; }
.num { display: inline-block; min-width: 22pt; color: #0e7490; }
.tag { font-size: 8pt; font-weight: 600; padding: 1.5pt 6pt; border-radius: 9pt; white-space: nowrap; }
.tag.ok { background: #dff3e9; color: #12633f; } .tag.attention { background: #fbefce; color: #7a5600; }
.tag.repaired { background: #e4e5f8; color: #3a3d9a; } .tag.refused { background: #f8dcd8; color: #8c2619; }
.kv th { width: 22%; text-align: left; vertical-align: top; color: #3a4b57; font-weight: 600; padding: 2.5pt 6pt 2.5pt 0; font-size: 9pt; }
.kv td { padding: 2.5pt 0; font-size: 9pt; vertical-align: top; }
.kv ul { margin: 0; padding-left: 12pt; } .kv li { margin: 0; }
.split { margin: 5pt 0 2pt; } .split th, .split td { border: .5pt solid #d6dee4; padding: 2.5pt 5pt; font-size: 8.4pt; text-align: left; }
.split th { background: #eaf3f6; } .split td.n { text-align: right; }
.x { color: #8a5a00; font-size: 7.8pt; }
.fix { margin: 2pt 0 0; font-size: 8.4pt; color: #3a4b57; }
.shows { margin-top: 6pt; background: #f3f8fa; padding: 5pt 7pt; border-radius: 3pt; }
.terms td, .terms th { border-bottom: .5pt solid #d6dee4; padding: 3pt 6pt 3pt 0; text-align: left; vertical-align: top; font-size: 9pt; }
.terms th { width: 24%; white-space: nowrap; }
.pb { break-before: page; }
"""

TERMS = [
    ("S1 / S2 / S3", "General 09:00-18:15, Evening 15:15-00:30 (next day), Night 00:15-09:30. Every shift is 9.25 hours; the 00:30 after "
                     "midnight on S2 is inside that figure, not extra."),
    ("WO, LV, NA", "WO is the weekly off (Saturday and Sunday). LV is approved leave. NA means not employed or not available that day."),
    ("Rotation engine", "The fast, deterministic engine. It is used when a file has no leave, restrictions or coverage targets. "
                        "Each person works one shift for the whole Monday-to-Sunday week and the shift moves one step every week."),
    ("CP-SAT", "The constraint solver. It is used when the file has leave, fixed or allowed shifts, or a Coverage sheet. "
               "Hard rules are never relaxed; targets are soft goals."),
    ("Short / surplus shift-days", "One team on one shift on one weekday is one entry. Short means fewer people than the target; with no "
                                   "targets the target is the even three-way split. On a team that does not divide by three these "
                                   "come as mirror pairs (one short, one over), which is rounding, not a missing person."),
    ("Unassigned", "A person with no working day all month (inactive, not employed in the month, or on leave all month). Always counted and listed."),
    ("Verdict", "Generated, no findings: nothing needs a look. Items to look at: the roster is valid but something is worth reviewing "
                "(for example shortages or unassigned people). Refused: no roster was produced and the reason is shown."),
]


def build() -> Path:
    n_ok = sum(outcome_kind(OUT[s.key])[0] == "ok" for s in sc.SCENARIOS)
    kinds = [outcome_kind(OUT[s.key])[0] for s in sc.SCENARIOS]
    when = dt.date.fromtimestamp((HERE / "outcomes.json").stat().st_mtime).isoformat()
    toc = summary_rows()
    cards = "\n".join(card(i, s) for i, s in enumerate(sc.SCENARIOS))
    terms = "".join(f"<tr><th>{esc(a)}</th><td>{esc(b)}</td></tr>" for a, b in TERMS)
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>ShiftFlow scenario guide</title><style>{CSS}</style></head><body>
<h1>ShiftFlow scenario guide</h1>
<p class="lead">{len(sc.SCENARIOS)} sample workbooks, one for each thing the scheduler can do, with what each file contains, what it
exercises and what actually happened when it was run.</p>
<div class="band"></div>
<p><b>How to use a file.</b> Open ShiftFlow (desktop app or the web edition), choose the .xlsx, pick the month named in the guide,
press Generate. Every file is synthetic ("Dummy" people, no real data) and lives in <span class="mono">samples/scenarios/</span>;
<span class="mono">python samples/scenarios/scenarios.py</span> rebuilds them.</p>
<p><b>How the outcomes were produced.</b> Nothing here is predicted. <span class="mono">measure.py</span> ran every file through the
real import, repair, scheduling and independent-validation code of ShiftFlow {esc(__version__)} on {when} and wrote
<span class="mono">outcomes.json</span>; this guide prints those numbers. Times are from the build machine and will differ on yours.
Where the guide says what a result shows, that is a description of the measured run.</p>
<p class="small">Result mix: {kinds.count('ok')} generated with no findings, {kinds.count('attention')} generated with items to look at,
{kinds.count('repaired')} repaired then generated, {kinds.count('refused')} refused with a reason. Files 24A/24B and 25A/25B are pairs with
identical people and one changed setting, so the effect of that setting can be compared.</p>
<h2>Terms used</h2><table class="terms">{terms}</table>
<h2 class="pb">All scenarios at a glance</h2>
<table class="sum"><colgroup><col style="width:5%"><col style="width:26%"><col style="width:19%"><col style="width:18%"><col style="width:32%"></colgroup><tr><th>#</th><th>File</th><th>Aspect</th><th>Outcome</th><th>Measured result</th></tr>{toc}</table>
<h2 class="pb">Each file in detail</h2>
{cards}
<p class="small">Generated by samples/scenarios/build_guide.py from samples/scenarios/outcomes.json. {n_ok} of {len(sc.SCENARIOS)} files
are clean runs; the others are deliberate: they show shortages, repairs or refusals so you can see how ShiftFlow reports them.</p>
</body></html>"""
    out_html = ROOT / "docs" / "ShiftFlow_Scenario_Guide.html"
    out_html.write_text(doc, encoding="utf-8")
    pdf = ROOT / "docs" / "ShiftFlow_Scenario_Guide.pdf"
    js = HERE / "_print.js"
    js.write_text(
        "const {chromium}=require('playwright');(async()=>{const b=await chromium.launch();const p=await b.newPage();"
        f"await p.goto('file://{out_html}');await p.pdf({{path:'{pdf}',format:'A4',printBackground:true,"
        "displayHeaderFooter:true,headerTemplate:'<span></span>',footerTemplate:\"<div style='font-size:8px;width:100%;"
        "text-align:center;color:#667'>ShiftFlow scenario guide - page <span class='pageNumber'></span> of <span class='totalPages'></span></div>\","
        "margin:{top:'16mm',bottom:'16mm',left:'14mm',right:'14mm'}});await b.close();})();")
    subprocess.run(["node", str(js)], check=True)
    js.unlink()
    shutil.copy(pdf, HERE / pdf.name)
    return pdf


if __name__ == "__main__":
    print("wrote", build())
