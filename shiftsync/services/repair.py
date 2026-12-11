"""One-click repair of import problems ("Fix all & generate").

Nothing is dropped silently: every action is recorded as a plain sentence in ``ImportResult.fixes`` and as a warning in
the validation report. The rules are deterministic and never touch business rules:

* a repeated Employee ID on a row that is the same person (same name, team and location) -> the repeat is merged
  into the first row (the first row's values are kept);
* a repeated Employee ID on a different person -> the person is KEPT and gets a new unique ID (``E101`` -> ``E101-2``);
* any other row-level error (missing name, bad date, unknown shift ...) cannot be guessed, so that row is set aside
  and listed; the rest of the workbook is scheduled.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from ..domain.employee import Employee, norm_key
from ..excel.reader import ImportResult, RowIssue, _split_source


@dataclass(frozen=True)
class RepairReport:
    merged: int
    renumbered: int
    set_aside: int
    unresolved: int  # errors a repair cannot touch (for example "no header row found")

    @property
    def changed(self) -> bool:
        return bool(self.merged or self.renumbered or self.set_aside)

    def sentence(self) -> str:
        parts = []
        if self.merged:
            parts.append(f"{self.merged} identical duplicate row(s) merged")
        if self.renumbered:
            parts.append(f"{self.renumbered} repeated ID(s) given a new unique ID")
        if self.set_aside:
            parts.append(f"{self.set_aside} row(s) that could not be fixed set aside")
        return "Fixed: " + ", ".join(parts) + "." if parts else "Nothing needed fixing."


def _same_person(a: Employee, b: Employee) -> bool:
    return (norm_key(a.name) == norm_key(b.name) and norm_key(a.team) == norm_key(b.team)
            and norm_key(a.location) == norm_key(b.location))


def _free_id(base: str, taken: set[str]) -> str:
    k = 2
    while f"{base}-{k}" in taken:
        k += 1
    return f"{base}-{k}"


def fix_import(imp: ImportResult) -> tuple[ImportResult, RepairReport]:
    """Return a repaired copy of ``imp`` (the original is left untouched) and what was done."""
    employees = list(imp.employees)
    by_id = {e.employee_id: e for e in employees}
    taken = set(by_id)
    fixes: list[str] = []
    issues: list[RowIssue] = []
    merged = renumbered = 0

    resolved_rows = set()
    for e in imp.rejected_duplicates:
        sheet, row = _split_source(e.source)
        resolved_rows.add((sheet, row))
        first = by_id.get(e.employee_id)
        if first is not None and _same_person(first, e):
            merged += 1
            msg = f"Duplicate Employee ID '{e.employee_id}' on {e.source} is the same person as {first.source}: merged into one."
            fixes.append(f"{e.name} ({e.employee_id}): repeated row {e.source} merged into {first.source}.")
        else:
            new_id = _free_id(e.employee_id, taken)
            taken.add(new_id)
            kept = replace(e, employee_id=new_id)
            employees.append(kept)
            by_id[new_id] = kept
            renumbered += 1
            msg = (f"Duplicate Employee ID '{e.employee_id}' on {e.source} belongs to a different person "
                   f"({e.name} vs {first.name if first else 'earlier row'}): kept as a separate employee with the new ID {new_id}.")
            fixes.append(f"{e.name}: ID '{e.employee_id}' was already used, now {new_id} ({e.source}).")
        issues.append(RowIssue(sheet, row, "Employee ID", "WARNING", "Fixed. " + msg))

    set_aside = unresolved = 0
    for i in imp.issues:
        if i.severity != "ERROR":
            issues.append(i)
            continue
        if (i.sheet, i.row) in resolved_rows and "uplicate" in i.message:
            continue  # replaced by the "Fixed." warning above
        if i.row > 0:
            set_aside += 1
            issues.append(RowIssue(i.sheet, i.row, i.column, "WARNING",
                                   f"Set aside (not scheduled): {i.message}"))
            fixes.append(f"Row {i.row} on '{i.sheet}' set aside: {i.column or 'row'} - {i.message}")
        else:
            unresolved += 1
            issues.append(i)

    # an unreadable row can carry several errors; count rows, not messages
    set_aside = len({(i.sheet, i.row) for i in issues if i.message.startswith("Set aside")})
    report = RepairReport(merged, renumbered, set_aside, unresolved)
    fixed = replace(imp, employees=employees, issues=issues, rejected_duplicates=[],
                    fixes=list(imp.fixes) + fixes)
    return fixed, report
