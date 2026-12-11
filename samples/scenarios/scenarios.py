"""Scenario sample workbooks for ShiftFlow: one file per aspect of the scheduler.

Every workbook is synthetic ("Dummy ..." people, no real data) and is built here, so they can be regenerated:

    python samples/scenarios/scenarios.py            # writes the .xlsx files next to this script

``SCENARIOS`` is also what ``measure.py`` and the PDF guide read, so the file name, the purpose, the inputs and
the recommended month stay in one place. Outcomes are never written by hand: ``measure.py`` runs every file
through the real engine and records what happened.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

HERE = Path(__file__).resolve().parent
HEAD = PatternFill("solid", fgColor="1F3A5F")

STD_HEADERS = ["Employee ID", "Employee Name", "Team", "Location", "Allowed Shifts", "Fixed Shift",
               "Start Date", "End Date", "Active", "Phone Number", "Leave Dates"]
COV_HEADERS = ["Team", "Location", "Week Start", "Date", "S1 Target", "S2 Target", "S3 Target",
               "S1 Min", "S2 Min", "S3 Min", "S1 Max", "S2 Max", "S3 Max"]
HIST_HEADERS = ["Employee ID", "Week Start", "Shift", "Phase", "S1 Count", "S2 Count", "S3 Count", "Last Shift End", "Anchor"]


@dataclass
class Scenario:
    key: str  # file name without .xlsx
    title: str
    aspect: str  # the capability being exercised
    inputs: list[str]  # what is in the file, in plain words
    months: list[tuple[int, int]] = field(default_factory=lambda: [(2026, 12)])
    sheets: dict[str, Any] = field(default_factory=dict)  # filled by the builder function
    build: Any = None  # callable(path) -> None, writes the workbook

    @property
    def filename(self) -> str:
        return f"{self.key}.xlsx"


# ------------------------------------------------------------------------------------------ helpers
def person(pid: str, name: str, team: str, loc: str = "Chennai", *, allowed: str | None = None, fixed: str | None = None,
           start: date | None = None, end: date | None = None, active: str = "Yes", phone: str | None = None,
           leave: str | None = None) -> list[Any]:
    return [pid, name, team, loc, allowed, fixed, start, end, active, phone or f"+91 90000 {zlib.crc32(pid.encode()) % 90000 + 10000}", leave]


def crew(prefix: str, team: str, n: int, loc: str = "Chennai", first: int = 1, **kw: Any) -> list[list[Any]]:
    """n synthetic people with stable IDs <prefix>001... and names '<Team> Person <i>'."""
    out = []
    for i in range(first, first + n):
        pid = f"{prefix}{i:03d}"
        out.append(person(pid, f"{team} Person {i}", team, loc, phone=f"+91 90000 {int(''.join(c for c in pid if c.isdigit()) or 0):05d}", **kw))
    return out


def _sheet(wb: Workbook, title: str, headers: list[str], rows: list[list[Any]]) -> None:
    ws = wb.create_sheet(title)
    ws.append(headers)
    for c in ws[1]:
        c.fill, c.font = HEAD, Font(bold=True, color="FFFFFF")
    for r in rows:
        ws.append(r)
    ws.freeze_panes = "A2"
    for i, h in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = max(12, len(h) + 4)
    for row in ws.iter_rows(min_row=2):
        for c in row:
            if isinstance(c.value, date):
                c.number_format = "yyyy-mm-dd"
            if isinstance(c.value, str) and (c.column_letter in ("A", "J")) and title == "Employees":
                c.number_format = "@"


def write(path: Path, employees: list[list[Any]], *, coverage: list[list[Any]] | None = None,
          policy: dict[str, str] | None = None, history: list[list[Any]] | None = None,
          availability: list[list[Any]] | None = None, headers: list[str] | None = None,
          instructions: str | None = None) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    if instructions:
        ws = wb.create_sheet("Notes")
        for line in instructions.splitlines():
            ws.append([line])
        ws.column_dimensions["A"].width = 110
    _sheet(wb, "Employees", headers or STD_HEADERS, employees)
    if coverage:
        _sheet(wb, "Coverage", COV_HEADERS, coverage)
    if policy:
        _sheet(wb, "Policy", ["Key", "Value", "Notes"], [[k, v, None] for k, v in policy.items()])
    if history:
        _sheet(wb, "Rotation History", HIST_HEADERS, history)
    if availability:
        _sheet(wb, "Availability", ["Employee ID", "Start Date", "End Date", "Status"], availability)
    wb.save(path)


def cov(team: str, loc: str | None = None, week: date | None = None, day: date | None = None,
        target: tuple[int | None, int | None, int | None] = (None, None, None),
        mn: tuple[int | None, int | None, int | None] = (None, None, None),
        mx: tuple[int | None, int | None, int | None] = (None, None, None)) -> list[Any]:
    return [team, loc, week, day, *target, *mn, *mx]


D = date


# ------------------------------------------------------------------------------------------ scenarios
def _s01(p: Path) -> None:
    emp = crew("A", "Alpha", 3) + crew("B", "Bravo", 15) + crew("C", "Charlie", 20) + crew("D", "Delta", 5)
    write(p, emp)


def _s02(p: Path) -> None:
    write(p, crew("S", "Solo", 1) + crew("P", "Pair", 2) + crew("T", "Trio", 3))


def _s03(p: Path) -> None:
    emp = crew("H", "Helpdesk", 12)
    emp[4][10] = "2026-12-08..2026-12-10"
    write(p, emp)


def _s04(p: Path) -> None:
    emp = crew("H", "Helpdesk", 12)
    emp[0][10] = "2026-12-07"
    emp[1][10] = "2026-12-14..2026-12-18, 2026-12-28"
    emp[2][10] = "2026-12-01; 2026-12-03; 2026-12-24..2026-12-25"
    av = [["H004", D(2026, 12, 9), D(2026, 12, 11), "Approved Leave"],
          ["H005", D(2026, 12, 16), D(2026, 12, 18), "Pending"],
          ["H006", D(2026, 12, 21), D(2026, 12, 22), "Rejected"]]
    write(p, emp, availability=av)


def _s05(p: Path) -> None:
    emp = crew("H", "Helpdesk", 12)
    emp[0][10] = "2026-12-01..2026-12-31"  # leave the whole month
    emp[1][8] = "No"  # inactive
    emp[2][7] = D(2026, 11, 30)  # employment ended before the month
    emp[3][6] = D(2027, 1, 4)  # starts after the month
    write(p, emp)


def _s06(p: Path) -> None:
    emp = crew("O", "Ops", 12)
    for i in (0, 1):
        emp[i][5] = "S1"
    emp[2][5] = "S3"
    emp[3][5] = "S2"
    write(p, emp)


def _s07(p: Path) -> None:
    emp = crew("O", "Ops", 12)
    emp[0][4] = "S1,S2"
    emp[1][4] = "S1,S2"
    emp[2][4] = "S3"
    emp[3][4] = "S1"
    emp[4][4] = "S2,S3"
    write(p, emp)


def _s08(p: Path) -> None:
    emp = crew("O", "Ops", 9)
    emp[0][4], emp[0][5] = "S1,S2", "S3"  # fixed to a shift the person is not allowed to work
    write(p, emp)


def _s09(p: Path) -> None:
    write(p, crew("H", "Helpdesk", 12), coverage=[cov("Helpdesk", target=(4, 4, 4))])


def _s10(p: Path) -> None:
    write(p, crew("H", "Helpdesk", 6), coverage=[cov("Helpdesk", target=(4, 4, 4))])


def _s11(p: Path) -> None:
    write(p, crew("H", "Helpdesk", 3), coverage=[cov("Helpdesk", mn=(None, None, 5))])


def _s12(p: Path) -> None:
    emp = crew("H", "Helpdesk", 18)
    cv = [cov("Helpdesk", target=(6, 6, 6)),
          cov("Helpdesk", week=D(2026, 12, 14), target=(8, 5, 5)),
          cov("Helpdesk", day=D(2026, 12, 24), target=(9, 3, 6))]
    write(p, emp, coverage=cv)


def _s13(p: Path) -> None:
    emp = crew("H", "Helpdesk", 12)
    write(p, emp, coverage=[cov("Helpdesk", target=(3, 3, 3), mx=(4, 4, 4))])


def _s14(p: Path) -> None:
    emp = crew("H", "Helpdesk", 9)
    last = ["S3", "S3", "S3", "S1", "S1", "S1", "S2", "S2", "S2"]
    hist = [[e[0], D(2026, 11, 23), last[i], 0, 1, 1, 1, None, D(2020, 1, 6)] for i, e in enumerate(emp)]
    write(p, emp, history=hist)


def _s15(p: Path) -> None:
    emp = crew("H", "Helpdesk", 12)
    emp[0][6] = D(2026, 12, 9)  # joins on the 9th
    emp[1][6] = D(2026, 12, 15)
    emp[2][7] = D(2026, 12, 10)  # leaves on the 10th
    emp[3][7] = D(2026, 12, 22)
    emp[4][6], emp[4][7] = D(2026, 12, 8), D(2026, 12, 18)  # present only for part of the month
    write(p, emp)


def _s16(p: Path) -> None:
    emp = crew("H", "Helpdesk", 8)
    emp.append(list(emp[1]))  # identical repeat of H002
    emp.append(list(emp[2]))  # identical repeat of H003
    other = person("H004", "Different Person", "Helpdesk", "Chennai", phone="+91 90000 77777")
    emp.append(other)  # same ID as H004 but a different person
    write(p, emp)


def _s17(p: Path) -> None:
    emp = crew("H", "Helpdesk", 10)
    emp.append(person("X001", "", "Helpdesk"))  # no name
    emp.append(person("X002", "No Team Person", ""))  # no team
    emp.append(person("X003", "Bad Date Person", "Helpdesk", start="31-31-2026"))  # unreadable date
    emp.append(person("X004", "Bad Shift Person", "Helpdesk", fixed="S9"))  # unknown shift
    emp.append(person("X005", "Bad Active Person", "Helpdesk", active="maybe"))  # unreadable Active
    write(p, emp)


def _s18(p: Path) -> None:
    hdr = ["Emp ID", "Full Name", "Team Name", "City", "Shifts Allowed", "Fixed", "Joining Date", "Last Day",
           "Status", "Mobile", "Leave"]
    emp = crew("Q", "Quality", 6)
    emp[0][9] = "+91 98765 43210"
    emp[1][9] = "09876543210"  # leading zero survives (kept as text)
    emp[2][8] = "Active"
    emp[3][8] = "Inactive"
    write(p, emp, headers=hdr)


def _multi_loc() -> list[list[Any]]:
    return (crew("M", "Support", 7, "Chennai", 1) + crew("M", "Support", 5, "Pune", 8) + crew("M", "Support", 4, "Delhi", 13))


def _s19(p: Path) -> None:
    write(p, _multi_loc(), policy={"pool_by": "TEAM_LOCATION"})


def _s20(p: Path) -> None:
    write(p, _multi_loc(), policy={"pool_by": "TEAM"})


def _s21(p: Path) -> None:
    write(p, crew("H", "Helpdesk", 12), policy={"weekend_policy": "STRICT_CALENDAR", "friday_mode": "ALTERNATE",
                                                 "friday_alt_end": "23:45"})


def _s22(p: Path) -> None:
    write(p, crew("H", "Helpdesk", 12), policy={"weekend_policy": "STRICT_CALENDAR", "friday_mode": "EXEMPT"})


def _s23(p: Path) -> None:
    write(p, crew("H", "Helpdesk", 12), policy={"max_weekly_hours": "40"})


def _rot12() -> list[list[Any]]:
    emp = crew("H", "Helpdesk", 12)
    emp[0][10] = "2026-12-08..2026-12-10"  # one person on leave
    emp[1][5] = "S3"  # one person fixed to nights
    return emp


def _s24a(p: Path) -> None:
    write(p, _rot12(), policy={"rotation_mode": "FLEXIBLE_FAIR"})


def _s24b(p: Path) -> None:
    write(p, _rot12(), policy={"rotation_mode": "STRICT_CYCLE"})


def _s25a(p: Path) -> None:
    write(p, crew("H", "Helpdesk", 14), coverage=[cov("Helpdesk", target=(3, 3, 3))], policy={"overflow_shift": "S3"})


def _s25b(p: Path) -> None:
    write(p, crew("H", "Helpdesk", 14), coverage=[cov("Helpdesk", target=(3, 3, 3))], policy={"overflow_shift": "S2"})


def _big(n_per: int, teams: list[str], locs: list[str], prefix: str) -> list[list[Any]]:
    out: list[list[Any]] = []
    k = 0
    for t in teams:
        for j in range(n_per):
            k += 1
            out.append(person(f"{prefix}{k:05d}", f"{t} Person {j + 1}", t, locs[j % len(locs)],
                              phone=f"+91 90000 {k:05d}"))
    return out


def _s26(p: Path) -> None:
    emp = _big(20, ["Automation", "Development", "Support", "Quality", "Platform"], ["Chennai", "Bengaluru", "Pune"], "L")
    for i in (3, 17, 33, 50, 71):
        emp[i][10] = "2026-12-14..2026-12-18"
    emp[8][5] = "S1"
    emp[44][4] = "S1,S2"
    write(p, emp, coverage=[cov("Support", target=(6, 6, 6)), cov("Platform", "Pune", target=(2, 2, 2))])


def _s27(p: Path) -> None:
    write(p, _big(100, [f"Team {c}" for c in "ABCDEFGHIJ"], ["Chennai", "Bengaluru", "Pune", "Delhi", "Mumbai"], "K"))


def _s28(p: Path) -> None:
    emp = crew("H", "Helpdesk", 6)
    wb = Workbook()
    wb.remove(wb.active)
    _sheet(wb, "Employees", STD_HEADERS, emp)
    ws = wb["Employees"]
    ws["B3"] = '=CONCATENATE("Dummy ", "Name")'  # a formula cell: never evaluated, the whole file is refused
    wb.save(p)


def _s29(p: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Stock List"
    ws.append(["Item", "Quantity", "Price"])
    ws.append(["Dummy item", 10, 2.5])
    wb.create_sheet("Notes").append(["This workbook is not an employee list."])
    wb.save(p)


def _s30(p: Path) -> None:
    """Built by measure.py from a real December export; see build_roundtrip()."""
    raise RuntimeError("built by build_roundtrip()")


def _s31(p: Path) -> None:
    write(p, crew("H", "Helpdesk", 9) + crew("P", "Payments", 7))


def _s32(p: Path) -> None:
    emp = crew("H", "Helpdesk", 12)
    emp[0][10] = "2026-12-14..2026-12-18"
    emp[1][10] = "2026-12-14..2026-12-18"
    emp[2][10] = "2026-12-14..2026-12-18"
    emp[3][10] = "2026-12-14..2026-12-18"
    write(p, emp, coverage=[cov("Helpdesk", target=(4, 4, 4))])


SCENARIOS: list[Scenario] = [
    Scenario("01_Even_Rotation_Team_Sizes_3_15_20_5", "Even rotation across different team sizes",
             "Default rotation: how a team is split over S1, S2 and S3, and how the split moves each week.",
             ["Four teams in one location: Alpha 3 people, Bravo 15, Charlie 20, Delta 5.",
              "No leave, no restrictions, no coverage targets, no policy sheet (defaults apply)."], build=_s01),
    Scenario("02_Tiny_Teams_1_2_3_People", "Teams too small to cover three shifts",
             "What happens when a team has fewer people than shifts.",
             ["Team Solo has 1 person, Pair has 2, Trio has 3. Nothing else is set."], build=_s02),
    Scenario("03_One_Person_On_Leave", "A single leave range",
             "Leave written in the Leave Dates column of the Employees sheet.",
             ["Team of 12; person 5 has leave 2026-12-08..2026-12-10."], build=_s03),
    Scenario("04_Leave_Formats_And_Approval_Status", "Different ways to enter leave, and which rows count",
             "Single dates, ranges, lists, plus an Availability sheet where only Approved leave counts.",
             ["Team of 12. Leave Dates column: a single date, a range plus a date, a list with a range.",
              "Availability sheet: one Approved Leave row, one Pending row, one Rejected row."], build=_s04),
    Scenario("05_Month_Long_Leave_Inactive_Not_Employed", "People who cannot be scheduled",
             "Whole-month leave, an inactive person, someone who left before the month, someone who joins after it.",
             ["Team of 12: person 1 on leave all of December, person 2 Active = No, person 3 End Date 2026-11-30, "
              "person 4 Start Date 2027-01-04."], build=_s05),
    Scenario("06_Fixed_Shifts", "Fixed shifts (no rotation for those people)",
             "A person with a Fixed Shift always works it; the others rotate around them.",
             ["Team of 12: two people fixed to S1, one to S3, one to S2; eight rotate."], build=_s06),
    Scenario("07_Allowed_Shift_Restrictions", "Per-person allowed shifts",
             "Shift restrictions such as S1 only, S3 only, or S1+S2.",
             ["Team of 12: two people allowed S1,S2; one S3 only; one S1 only; one S2,S3; seven unrestricted."], build=_s07),
    Scenario("08_Fixed_Shift_Not_Allowed", "A restriction that contradicts itself",
             "Fixed Shift S3 for a person who is only allowed S1,S2.",
             ["Team of 9; person 1 has Allowed Shifts S1,S2 and Fixed Shift S3."], build=_s08),
    Scenario("09_Coverage_Targets_Met", "Coverage targets that the team can meet",
             "A Coverage sheet with a target of 4 on every shift for a team of 12 (uses the constraint solver).",
             ["Team of 12. Coverage: Helpdesk S1/S2/S3 target 4/4/4."], build=_s09),
    Scenario("10_Coverage_Target_Too_High", "Targets larger than the team",
             "A soft target the team cannot reach: shortages are reported, not hidden.",
             ["Team of 6. Coverage: Helpdesk S1/S2/S3 target 4/4/4 (12 needed, 6 available)."], build=_s10),
    Scenario("11_Coverage_Hard_Minimum_Impossible", "A hard minimum that cannot be met",
             "An S3 minimum of 5 for a team of 3: the engine must refuse and explain, never relax the rule.",
             ["Team of 3. Coverage: Helpdesk S3 minimum 5."], build=_s11),
    Scenario("12_Coverage_Week_And_Date_Overrides", "Targets that change by week and by day",
             "A default target, a week override (14 Dec) and a one-day override (24 Dec).",
             ["Team of 18. Default 6/6/6; week of 2026-12-14 is 8/5/5; the date 2026-12-24 is 9/3/6."], build=_s12),
    Scenario("13_Coverage_Maximum_Caps", "Targets with hard maximum limits",
             "Target 3 per shift plus a hard maximum of 4 per shift for a team of 12.",
             ["Team of 12. Coverage: target 3/3/3 and max 4/4/4."], build=_s13),
    Scenario("14_Rotation_History_Continuation", "Rotation continues from last month",
             "A Rotation History sheet gives each person's last shift of the previous month.",
             ["Team of 9 with last shifts S3 (3 people), S1 (3), S2 (3) for the week of 2026-11-23."], build=_s14),
    Scenario("15_Joiners_And_Leavers_Mid_Month", "Start and end dates inside the month",
             "People who join or leave during the month are scheduled only for the days they are employed.",
             ["Team of 12: two joiners (9 Dec, 15 Dec), two leavers (10 Dec, 22 Dec), one present 8-18 Dec."], build=_s15),
    Scenario("16_Duplicate_IDs_Auto_Repair", "Repeated employee IDs",
             "One-click repair: identical repeats are merged, a different person with a used ID gets a new ID.",
             ["8 people, two exact repeated rows (H002, H003) and one different person re-using ID H004."], build=_s16),
    Scenario("17_Invalid_Rows_Set_Aside", "Unusable rows are listed, never guessed",
             "Missing name, missing team, unreadable date, unknown shift, unreadable Active value.",
             ["10 good rows plus five bad rows (X001-X005), one fault each."], build=_s17),
    Scenario("18_Flexible_Headers_And_Phone_Numbers", "Different column names and phone formats",
             "Headers such as Emp ID, Full Name, Team Name, City, Mobile are recognised; phone text is kept exactly.",
             ["Six people. Column names differ from the template; one phone starts with 0; Status is Active/Inactive."], build=_s18),
    Scenario("19_Multi_Location_Pool_By_Team_Location", "One team across three cities, pooled per city",
             "Policy pool_by = TEAM_LOCATION: each location of the team is balanced on its own.",
             ["Team Support: 7 in Chennai, 5 in Pune, 4 in Delhi. Policy sheet: pool_by TEAM_LOCATION."], build=_s19),
    Scenario("20_Multi_Location_Pool_By_Team", "The same people, pooled per team",
             "Policy pool_by = TEAM: the whole team is balanced together, whatever the city.",
             ["The same 16 people as scenario 19. Policy sheet: pool_by TEAM."], build=_s20),
    Scenario("21_Strict_Calendar_Friday_Alternate", "Strict weekend with a shorter Friday evening",
             "Policy weekend_policy STRICT_CALENDAR with friday_mode ALTERNATE (Friday S2 ends at 23:45).",
             ["Team of 12. Policy sheet: weekend_policy, friday_mode ALTERNATE, friday_alt_end 23:45."], build=_s21),
    Scenario("22_Strict_Calendar_Friday_Exempt", "Strict weekend with Friday evening off",
             "Policy friday_mode EXEMPT: nobody works Friday S2.",
             ["Team of 12. Policy sheet: weekend_policy STRICT_CALENDAR, friday_mode EXEMPT."], build=_s22),
    Scenario("23_Weekly_Hours_Cap_Too_Tight", "A weekly hours limit below one full week",
             "max_weekly_hours = 40 while a five-day week is 46.25 hours: the validator must object.",
             ["Team of 12. Policy sheet: max_weekly_hours 40."], build=_s23),
    Scenario("24A_Rotation_Flexible_Fair_With_Leave_And_Fixed", "Flexible fair rotation (the default) with leave and a fixed shift",
             "Policy rotation_mode FLEXIBLE_FAIR. Compare with 24B, which has identical people and a different mode.",
             ["Team of 12; person 1 on leave 8-10 Dec; person 2 fixed to S3. Policy sheet: rotation_mode FLEXIBLE_FAIR."], build=_s24a),
    Scenario("24B_Rotation_Strict_Cycle_With_Leave_And_Fixed", "Strict cycle rotation with the same people",
             "Policy rotation_mode STRICT_CYCLE keeps every person on the S1-S2-S3 cycle, so the split is less even than 24A.",
             ["The same 12 people as 24A. Policy sheet: rotation_mode STRICT_CYCLE."], build=_s24b),
    Scenario("25A_Overflow_Shift_S3_With_Targets", "Where the people above the target go: S3 (the default)",
             "Targets of 3 per shift for 14 people leave 5 extra people; policy overflow_shift S3 sends them to nights.",
             ["Team of 14; Coverage target 3/3/3. Policy sheet: overflow_shift S3."], build=_s25a),
    Scenario("25B_Overflow_Shift_S2_With_Targets", "Where the people above the target go: S2",
             "The same 14 people and targets as 25A, but overflow_shift S2 sends the extra people to the evening shift.",
             ["The same file as 25A. Policy sheet: overflow_shift S2."], build=_s25b),
    Scenario("26_Mixed_Constraints_100_Employees", "A realistic mix at 100 people",
             "Five teams, three cities, leave, a fixed shift, a restriction and two coverage rows together.",
             ["100 people in 5 teams across Chennai, Bengaluru, Pune; five people on leave 14-18 Dec; one fixed S1; "
              "one allowed S1,S2; Coverage rows for Support and for Platform/Pune."], build=_s26),
    Scenario("27_Large_1000_Employees", "Volume: 1,000 people",
             "Ten teams of 100 in five cities, no constraints; the fast path at scale.",
             ["1,000 people, ten teams, five locations. No leave, no restrictions, no coverage rows."], build=_s27),
    Scenario("28_Formula_Cell_Row_Set_Aside", "A cell that holds a formula",
             "Formulas are never evaluated: the row that contains one is set aside and listed; the other rows are scheduled.",
             ["Six people, but one name cell holds the formula =CONCATENATE(...)."], build=_s28),
    Scenario("29_Wrong_Workbook_Not_An_Employee_List", "A file that is not an employee list",
             "A workbook with no Employees sheet and no name or team columns is refused with a plain message.",
             ["One sheet 'Stock List' with columns Item, Quantity and Price."], build=_s29),
    Scenario("30_Previous_Month_Roster_As_Next_Month_Input", "Last month's output reused as this month's input",
             "A roster exported for December is uploaded for January: Employees, Rotation History, Coverage and Policy sheets round-trip.",
             ["A real exported December roster (40 people). Use it for January 2027."],
             months=[(2027, 1)], build=_s30),
    Scenario("31_Month_Edge_Cases", "The same file in five different months",
             "Month starts and ends mid-week, a 28-day February, a leap-year February, a 31-day month.",
             ["Two teams (9 and 7 people). Run for Nov 2026, Dec 2026, Jan 2027, Feb 2027 and Feb 2028."],
             months=[(2026, 11), (2026, 12), (2027, 1), (2027, 2), (2028, 2)], build=_s31),
    Scenario("32_Leave_Causes_Shortage_With_Targets", "Leave that creates a real staffing gap",
             "A coverage target of 4 per shift, with four of 12 people on leave for a week.",
             ["Team of 12; target 4/4/4; four people on leave 14-18 Dec."], build=_s32),
]


def build_all(folder: Path = HERE) -> list[Path]:
    out = []
    for sc in SCENARIOS:
        path = folder / sc.filename
        if sc.key.startswith("30_"):
            continue  # built from a real export in measure.py (needs the engine)
        sc.build(path)
        out.append(path)
    return out


if __name__ == "__main__":
    for f in build_all():
        print("wrote", f.name)
