"""Secure, read-only import of the single source workbook into in-memory objects."""

from __future__ import annotations

import hashlib
from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path

from openpyxl import load_workbook

from ..domain.employee import Employee, norm_key
from ..domain.policies import (
    CoverageRule,
    CoverageTable,
    HistoryRecord,
    RotationHistory,
    SchedulingPolicy,
)
from ..domain.shift import ALL_SHIFTS, get_tz
from .normalizer import (
    FIELD_LABELS,
    REQUIRED_FIELDS,
    CellError,
    RawCell,
    cell_text,
    check_injection,
    detect_mapping,
    norm_header,
    parse_bool,
    parse_date,
    parse_date_list,
    parse_datetime,
    parse_nonneg_int,
    parse_shift,
    parse_shift_list,
    policy_from_pairs,
)
from .safety import DEFAULT_LIMITS, Limits, UnsafeWorkbookError, check_workbook_file

CONTROL_NAMES = {
    "coverage": "coverage", "policy": "policy", "rotationhistory": "history", "history": "history",
    "availability": "availability", "leave": "availability", "leaves": "availability",
    "instructions": "info", "readme": "info", "datadictionary": "info", "dictionary": "info", "notes": "info",
    "roster": "output", "teamsummary": "output", "employeerotation": "output", "assignmentdetail": "output",
    "shifttimingspolicy": "output", "validationexceptions": "output", "errors": "output",
}
HEADER_SEARCH_ROWS = 30


@dataclass
class RowIssue:
    sheet: str
    row: int
    column: str
    severity: str  # ERROR | WARNING
    message: str


@dataclass
class SheetInfo:
    name: str
    kind: str  # employees | control:<role> | unknown | empty
    header_row: int | None = None
    headers: list[str] = field(default_factory=list)
    mapping: dict[str, int | None] = field(default_factory=dict)
    data_rows: int = 0
    sample: list[list[str]] = field(default_factory=list)
    team_from_sheet_name: bool = False
    notes: list[str] = field(default_factory=list)


@dataclass
class WorkbookInspection:
    path: str
    sheets: list[SheetInfo]
    selected: list[str]
    layout: str  # single | per_team | multi | none
    sha256: str
    warnings: list[str] = field(default_factory=list)

    def sheet(self, name: str) -> SheetInfo:
        return next(s for s in self.sheets if s.name == name)


@dataclass
class ImportOptions:
    sheets: list[str] = field(default_factory=list)  # employee sheets to import
    mappings: dict[str, dict[str, int | None]] = field(default_factory=dict)
    header_rows: dict[str, int] = field(default_factory=dict)
    team_from_sheet_name: dict[str, bool] = field(default_factory=dict)
    fill_down_team: bool = False  # blank Team cells repeat the previous team (grouped layout)
    team_header_rows: bool = False  # a row with a single cell is a team heading for the rows below
    default_location: str = "Default"
    timezone: str = "Asia/Kolkata"
    limits: Limits = DEFAULT_LIMITS


@dataclass
class ImportResult:
    employees: list[Employee]
    issues: list[RowIssue]
    coverage: CoverageTable
    history: RotationHistory
    policy: SchedulingPolicy | None
    policy_found: bool
    meta: dict[str, str]
    sha256: str
    source_name: str
    rows_read: int = 0
    id_generated: int = 0
    availability_rows: int = 0
    control_sheets: dict[str, str] = field(default_factory=dict)
    layout: str = "single"
    team_variants: dict[str, list[str]] = field(default_factory=dict)
    rejected_duplicates: list[Employee] = field(default_factory=list)  # rows set aside for a repeated ID (see services.repair)
    fixes: list[str] = field(default_factory=list)  # what "Fix all" did, one plain sentence each

    @property
    def errors(self) -> list[RowIssue]:
        return [i for i in self.issues if i.severity == "ERROR"]

    @property
    def warnings(self) -> list[RowIssue]:
        return [i for i in self.issues if i.severity == "WARNING"]

    @property
    def teams(self) -> list[str]:
        return sorted({e.team for e in self.employees})

    @property
    def locations(self) -> list[str]:
        return sorted({e.location for e in self.employees})

    @property
    def can_schedule(self) -> bool:
        return bool(self.employees) and not self.errors

    @property
    def fixable(self) -> bool:
        """True when problems exist that "Fix all" can resolve (row-level errors; file-level errors cannot be repaired)."""
        return any(i.row > 0 for i in self.errors) or bool(self.rejected_duplicates)


# --------------------------------------------------------------------------- low-level
def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_rows(ws, limits: Limits) -> list[list[RawCell]]:
    rows: list[list[RawCell]] = []
    for r_idx, row in enumerate(ws.iter_rows(max_col=limits.max_cols), start=1):
        if r_idx > limits.max_rows:
            raise UnsafeWorkbookError(f"Sheet '{ws.title}' has more than {limits.max_rows:,} rows.")
        cells = []
        for c in row:
            v = getattr(c, "value", None)
            cells.append(RawCell(v, getattr(c, "data_type", "n") == "f", getattr(c, "number_format", "General")))
        while cells and cells[-1].value is None and not cells[-1].is_formula:
            cells.pop()
        rows.append(cells)
    while rows and not rows[-1]:
        rows.pop()
    return rows


def _open(path: str | Path, limits: Limits):
    check_workbook_file(path, limits)
    try:
        wb = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    except Exception as exc:  # openpyxl raises many types for malformed files
        raise UnsafeWorkbookError(f"The workbook could not be read: {type(exc).__name__}.") from exc
    if len(wb.sheetnames) > limits.max_sheets:
        wb.close()
        raise UnsafeWorkbookError(f"The workbook has more than {limits.max_sheets} sheets.")
    return wb


def _cell(row: list[RawCell], idx: int | None) -> RawCell:
    if idx is None or idx >= len(row):
        return RawCell()
    return row[idx]


def _find_header(rows: list[list[RawCell]]) -> tuple[int | None, dict[str, int | None]]:
    best: tuple[int, int, dict] | None = None
    for i, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        vals = [c.value for c in row]
        if sum(1 for v in vals if v not in (None, "")) < 2:
            continue
        mp = detect_mapping(vals)
        score = sum(1 for v in mp.values() if v is not None)
        if mp["name"] is not None and score >= 2 and (best is None or score > best[0]):
            best = (score, i, mp)
    if best is None:
        return None, {}
    return best[1], best[2]


def _classify(name: str) -> str:
    role = CONTROL_NAMES.get(norm_header(name))
    return f"control:{role}" if role else "employees?"


# --------------------------------------------------------------------------- inspection
def inspect_workbook(path: str | Path, limits: Limits = DEFAULT_LIMITS) -> WorkbookInspection:
    """Preview step: classify sheets and propose a column mapping. Nothing is scheduled from this."""
    p = Path(path)
    wb = _open(p, limits)
    sheets: list[SheetInfo] = []
    try:
        for ws in wb.worksheets:
            rows = _read_rows(ws, limits)
            kind = _classify(ws.title)
            info = SheetInfo(ws.title, "empty" if not rows else kind)
            if rows and kind == "employees?":
                hdr, mp = _find_header(rows)
                if hdr is None:
                    info.kind = "unknown"
                    info.notes.append("No header row with an employee-name column was found in the first 30 rows.")
                else:
                    info.kind = "employees"
                    info.header_row = hdr + 1
                    info.headers = [str(c.value or "") for c in rows[hdr]]
                    info.mapping = mp
                    body = rows[hdr + 1:]
                    info.data_rows = sum(1 for r in body if any(c.value not in (None, "") for c in r))
                    info.sample = [[_safe_preview(c) for c in r] for r in body[:6]]
                    if mp.get("team") is None:
                        info.team_from_sheet_name = True
                        info.notes.append(f"No Team column: team '{ws.title}' will be inferred from the sheet name "
                                          "(confirm in the preview).")
                    missing = [FIELD_LABELS[f] for f in REQUIRED_FIELDS if mp.get(f) is None
                               and not (f == "team" and info.team_from_sheet_name)]
                    if missing:
                        info.notes.append("Required column(s) not detected: " + ", ".join(missing))
            elif rows and kind.startswith("control"):
                info.data_rows = max(0, len(rows) - 1)
                info.headers = [str(c.value or "") for c in rows[0]]
            sheets.append(info)
    finally:
        wb.close()
    emp_sheets = [s for s in sheets if s.kind == "employees"]
    named = [s for s in emp_sheets if norm_header(s.name) == "employees"]
    warnings: list[str] = []
    if named:
        selected = [named[0].name]
        layout = "single"
        if len(emp_sheets) > 1:
            warnings.append("Sheet 'Employees' was used; other sheets that look like employee lists were ignored.")
    else:
        selected = [s.name for s in emp_sheets]
        layout = "none" if not selected else ("single" if len(selected) == 1 else
                                              "per_team" if all(s.team_from_sheet_name for s in emp_sheets) else "multi")
    if not selected:
        warnings.append("No employee sheet was detected. Pick a sheet and map its columns manually.")
    return WorkbookInspection(str(p), sheets, selected, layout, _file_sha256(p), warnings)


def _safe_preview(c: RawCell) -> str:
    if c.is_formula:
        return "<formula>"
    return "" if c.value is None else str(c.value)[:40]


# --------------------------------------------------------------------------- import
def default_options(insp: WorkbookInspection) -> ImportOptions:
    o = ImportOptions(sheets=list(insp.selected))
    for s in insp.sheets:
        if s.kind == "employees":
            o.mappings[s.name] = dict(s.mapping)
            o.header_rows[s.name] = s.header_row or 1
            o.team_from_sheet_name[s.name] = s.team_from_sheet_name
    return o


def import_workbook(path: str | Path, options: ImportOptions | None = None) -> ImportResult:
    p = Path(path)
    limits = (options.limits if options else DEFAULT_LIMITS)
    insp = inspect_workbook(p, limits)
    opts = options or default_options(insp)
    if not opts.sheets:
        opts.sheets = list(insp.selected)
    wb = _open(p, limits)
    issues: list[RowIssue] = []
    employees: list[Employee] = []
    rows_read = 0
    control_found: dict[str, str] = {}
    meta: dict[str, str] = {}
    try:
        for s in insp.sheets:
            if s.kind.startswith("control:"):
                control_found[s.kind.split(":", 1)[1]] = s.name
        for name in opts.sheets:
            if name not in wb.sheetnames:
                issues.append(RowIssue(name, 0, "", "ERROR", "Selected sheet does not exist in the workbook."))
                continue
            rows = _read_rows(wb[name], limits)
            mapping = opts.mappings.get(name)
            hdr = opts.header_rows.get(name)
            if mapping is None or hdr is None:
                h, mp = _find_header(rows)
                if h is None:
                    issues.append(RowIssue(name, 0, "", "ERROR", "No header row found; map the columns manually."))
                    continue
                mapping, hdr = mp, h + 1
            from_name = opts.team_from_sheet_name.get(name, mapping.get("team") is None)
            n, emps = _import_sheet(name, rows, mapping, hdr, from_name, opts, issues)
            rows_read += n
            employees.extend(emps)
        rejected: list[Employee] = []
        employees = _assign_ids_and_dedupe(employees, issues, rejected)
        employees, variants = _canonical_teams(employees, issues)
        tz = opts.timezone
        policy = None
        policy_found = False
        if "policy" in control_found:
            policy, pol_found_issues, meta = _read_policy(wb[control_found["policy"]], limits)
            issues.extend(pol_found_issues)
            policy_found = True
            tz = policy.timezone if policy else tz
        coverage = CoverageTable()
        if "coverage" in control_found:
            coverage, cissues = _read_coverage(wb[control_found["coverage"]], limits)
            issues.extend(cissues)
            known = {norm_key(e.team) for e in employees}
            for r in coverage.rules:
                if norm_key(r.team) not in known:
                    issues.append(RowIssue(control_found["coverage"], 0, "Team", "WARNING",
                                           f"Coverage row for unknown team '{r.team}' is ignored."))
        history = RotationHistory()
        if "history" in control_found:
            history, hissues = _read_history(wb[control_found["history"]], limits, tz)
            issues.extend(hissues)
        avail_rows = 0
        if "availability" in control_found:
            employees, avail_rows, aissues = _apply_availability(wb[control_found["availability"]], limits, employees)
            issues.extend(aissues)
    finally:
        wb.close()
    return ImportResult(
        employees=employees, issues=issues, coverage=coverage, history=history, policy=policy,
        policy_found=policy_found, meta=meta, sha256=insp.sha256, source_name=p.name, rows_read=rows_read,
        id_generated=sum(1 for e in employees if e.id_generated), availability_rows=avail_rows,
        control_sheets=control_found, layout=insp.layout, team_variants=variants, rejected_duplicates=rejected,
    )


def _import_sheet(sheet: str, rows, mapping, hdr: int, team_from_sheet: bool, opts: ImportOptions,
                  issues: list[RowIssue]) -> tuple[int, list[Employee]]:
    out: list[Employee] = []
    current_team = sheet if team_from_sheet else ""
    n_rows = 0
    name_col = mapping.get("name")
    if name_col is None:
        issues.append(RowIssue(sheet, hdr, "Employee Name", "ERROR", "No Employee Name column is mapped."))
        return 0, out
    if mapping.get("team") is None and not team_from_sheet:
        issues.append(RowIssue(sheet, hdr, "Team", "ERROR", "No Team column is mapped and sheet-name inference is off."))
        return 0, out
    for r_idx in range(hdr, len(rows)):
        row = rows[r_idx]
        xl_row = r_idx + 1
        if not any(c.value not in (None, "") or c.is_formula for c in row):
            continue
        non_empty = [i for i, c in enumerate(row) if c.value not in (None, "")]
        if opts.team_header_rows and len(non_empty) == 1:
            try:
                current_team = cell_text(row[non_empty[0]])
            except CellError as exc:
                issues.append(RowIssue(sheet, xl_row, "Team", "ERROR", str(exc)))
            continue
        n_rows += 1
        errs_before = len(issues)

        def txt(field_name: str, required: bool = False, label: str | None = None, row=row, xl_row=xl_row) -> str:
            idx = mapping.get(field_name)
            lab = label or FIELD_LABELS[field_name]
            try:
                t = cell_text(_cell(row, idx))
            except CellError as exc:
                issues.append(RowIssue(sheet, xl_row, lab, "ERROR", str(exc)))
                return ""
            if t:
                bad = check_injection(t)
                if bad:
                    issues.append(RowIssue(sheet, xl_row, lab, "ERROR", f"Value {bad}."))
                    return ""
            if required and not t and not any(i.sheet == sheet and i.row == xl_row and i.column == lab for i in issues):
                issues.append(RowIssue(sheet, xl_row, lab, "ERROR", f"{lab} is required."))
            return t

        name = txt("name", True)
        team = txt("team", True) if mapping.get("team") is not None else current_team
        if mapping.get("team") is not None and not team and (opts.fill_down_team or opts.team_header_rows) and current_team:
            team = current_team
            # remove the 'required' error just added for blank Team
            issues[:] = [i for i in issues if not (i.sheet == sheet and i.row == xl_row and i.column == "Team")]
        if team:
            current_team = team
        if not team and mapping.get("team") is None:
            issues.append(RowIssue(sheet, xl_row, "Team", "ERROR", "Team is required."))
        location = txt("location") or opts.default_location
        emp_id = txt("id")
        phone = txt("phone")
        allowed = ALL_SHIFTS
        fixed = None
        start = end = None
        active = True
        leave: frozenset[date] = frozenset()
        try:
            allowed = parse_shift_list(txt("allowed"))
        except CellError as exc:
            issues.append(RowIssue(sheet, xl_row, "Allowed Shifts", "ERROR", str(exc)))
        try:
            ft = txt("fixed")
            fixed = parse_shift(ft) if ft else None
            if fixed is not None and fixed not in allowed:
                issues.append(RowIssue(sheet, xl_row, "Fixed Shift", "ERROR",
                                       f"Fixed shift {fixed.value} is not in the allowed shifts."))
        except CellError as exc:
            issues.append(RowIssue(sheet, xl_row, "Fixed Shift", "ERROR", str(exc)))
        for key, label in (("start", "Start Date"), ("end", "End Date")):
            c = _cell(row, mapping.get(key))
            if c.value not in (None, "") or c.is_formula:
                try:
                    if c.is_formula:
                        raise CellError("formula-based value")
                    d = parse_date(c.value)
                    start, end = (d, end) if key == "start" else (start, d)
                except CellError as exc:
                    issues.append(RowIssue(sheet, xl_row, label, "ERROR", str(exc)))
        if start and end and end < start:
            issues.append(RowIssue(sheet, xl_row, "End Date", "ERROR", "End date is before start date."))
        try:
            active = parse_bool(txt("active"))
        except CellError as exc:
            issues.append(RowIssue(sheet, xl_row, "Active", "ERROR", str(exc)))
        try:
            leave = parse_date_list(_cell(row, mapping.get("leave")))
        except CellError as exc:
            issues.append(RowIssue(sheet, xl_row, "Leave Dates", "ERROR", str(exc)))
        if any(i.severity == "ERROR" for i in issues[min(errs_before, len(issues)):]):
            continue
        out.append(Employee(
            employee_id=emp_id, name=name, team=team, location=location, allowed_shifts=allowed,
            fixed_shift=fixed, start_date=start, end_date=end, active=active, leave_dates=leave,
            source=f"{sheet}!row {xl_row}", phone=phone,
        ))
    return n_rows, out


def _assign_ids_and_dedupe(emps: list[Employee], issues: list[RowIssue],
                           rejected: list[Employee] | None = None) -> list[Employee]:
    """Explicit IDs must be unique (never merge people). Missing IDs get deterministic session IDs."""
    seen: dict[str, Employee] = {}
    out: list[Employee] = []
    generated_counter: Counter[str] = Counter()
    gen_warned = False
    for e in emps:
        if e.employee_id:
            if e.employee_id in seen:
                first = seen[e.employee_id]
                sheet, row = _split_source(e.source)
                issues.append(RowIssue(sheet, row, "Employee ID", "ERROR",
                                       f"Duplicate Employee ID '{e.employee_id}' (first seen at {first.source}). "
                                       "Employees are never merged automatically; give each person a unique ID."))
                if rejected is not None:
                    rejected.append(e)
                continue
            seen[e.employee_id] = e
            out.append(e)
            continue
        base = hashlib.sha1(f"{norm_key(e.team)}|{norm_key(e.location)}|{norm_key(e.name)}".encode()).hexdigest()[:8].upper()
        generated_counter[base] += 1
        k = generated_counter[base]
        eid = f"AUTO-{base}" + (f"-{k}" if k > 1 else "")
        if k > 1:
            sheet, row = _split_source(e.source)
            issues.append(RowIssue(sheet, row, "Employee ID", "WARNING",
                                   f"Same team/location/name as an earlier row: kept as a SEPARATE person with "
                                   f"generated ID {eid}. Add real Employee IDs to be sure."))
        gen_warned = True
        ne = replace(e, employee_id=eid, id_generated=True)
        seen[eid] = ne
        out.append(ne)
    if gen_warned:
        issues.append(RowIssue("", 0, "Employee ID", "WARNING",
                               "Some employees have no Employee ID; session IDs were generated from team/location/name. "
                               "Renames or transfers will break rotation continuity - supply stable IDs."))
    return out


def _split_source(src: str) -> tuple[str, int]:
    try:
        sheet, rest = src.rsplit("!row ", 1)
        return sheet, int(rest)
    except ValueError:
        return src, 0


def _canonical_teams(emps: list[Employee], issues: list[RowIssue]):
    """Teams that differ only by case/whitespace are one team (reported, never silent)."""
    spell: dict[str, Counter] = {}
    for e in emps:
        spell.setdefault(norm_key(e.team), Counter())[" ".join(e.team.split())] += 1
        spell.setdefault("loc:" + norm_key(e.location), Counter())[" ".join(e.location.split())] += 1
    canon = {k: c.most_common(1)[0][0] for k, c in spell.items()}
    variants = {canon[k]: sorted(c) for k, c in spell.items() if len(c) > 1}
    for k, vs in variants.items():
        issues.append(RowIssue("", 0, "Team/Location", "WARNING",
                               f"Spelling variants treated as the same value '{k}': {', '.join(vs)}."))
    out = [replace(e, team=canon[norm_key(e.team)], location=canon["loc:" + norm_key(e.location)]) for e in emps]
    return out, variants


# ------------------------------------------------------------------ control sheets
def _kv_rows(ws, limits):
    rows = _read_rows(ws, limits)
    return rows


def _read_policy(ws, limits):
    rows = _read_rows(ws, limits)
    pairs = []
    issues: list[RowIssue] = []
    meta: dict[str, str] = {}
    for i, r in enumerate(rows, start=1):
        if len(r) < 2:
            continue
        try:
            k, v = cell_text(r[0]), cell_text(r[1])
        except CellError as exc:
            issues.append(RowIssue(ws.title, i, "Value", "ERROR", str(exc)))
            continue
        if norm_header(k) in ("key", "setting", "parameter"):
            continue
        if norm_header(k) in ("generatedfor", "generatedat", "inputfingerprint", "rulesversion", "appversion",
                              "anchorusedforrotation", "nextmonthhint"):
            meta[norm_header(k)] = v
            continue
        pairs.append((k, v))
    pol, probs = policy_from_pairs(pairs)
    for p in probs:
        issues.append(RowIssue(ws.title, 0, "Policy", "WARNING", p))
    return pol, issues, meta


_COV_COLS = {
    "team": "team", "location": "location", "weekstart": "week", "date": "date",
    "s1target": ("target", 0), "s2target": ("target", 1), "s3target": ("target", 2),
    "s1min": ("min", 0), "s2min": ("min", 1), "s3min": ("min", 2),
    "s1max": ("max", 0), "s2max": ("max", 1), "s3max": ("max", 2),
}


def _read_coverage(ws, limits):
    rows = _read_rows(ws, limits)
    issues: list[RowIssue] = []
    rules: list[CoverageRule] = []
    if not rows:
        return CoverageTable(), issues
    hdr = {}
    for i, c in enumerate(rows[0]):
        key = norm_header(c.value)
        key = {"mon": "weekstart", "weekcommencing": "weekstart"}.get(key, key)
        if key in _COV_COLS:
            hdr[key] = i
    if "team" not in hdr:
        issues.append(RowIssue(ws.title, 1, "Team", "ERROR", "Coverage sheet needs a Team column."))
        return CoverageTable(), issues
    for r_idx, row in enumerate(rows[1:], start=2):
        if not any(c.value not in (None, "") for c in row):
            continue
        try:
            team = cell_text(_cell(row, hdr["team"]))
            loc = cell_text(_cell(row, hdr.get("location"))) if "location" in hdr else ""
            if not team:
                raise CellError("Team is required")
            wk = on = None
            if "weekstart" in hdr and _cell(row, hdr["weekstart"]).value not in (None, ""):
                wk = parse_date(_cell(row, hdr["weekstart"]).value)
                if wk.weekday() != 0:
                    raise CellError(f"Week Start {wk} is not a Monday")
            if "date" in hdr and _cell(row, hdr["date"]).value not in (None, ""):
                on = parse_date(_cell(row, hdr["date"]).value)
            vals: dict[str, list[int | None]] = {"target": [None] * 3, "min": [None] * 3, "max": [None] * 3}
            for key, col in hdr.items():
                spec = _COV_COLS[key]
                if isinstance(spec, tuple):
                    vals[spec[0]][spec[1]] = parse_nonneg_int(_cell(row, col))
            for i in range(3):
                lo, t, hi = vals["min"][i], vals["target"][i], vals["max"][i]
                if lo is not None and t is not None and lo > t:
                    raise CellError(f"S{i + 1}: minimum {lo} is greater than target {t}")
                if t is not None and hi is not None and t > hi:
                    raise CellError(f"S{i + 1}: target {t} is greater than maximum {hi}")
                if lo is not None and hi is not None and lo > hi:
                    raise CellError(f"S{i + 1}: minimum {lo} is greater than maximum {hi}")
            def tri(v: list[int | None]) -> tuple[int | None, int | None, int | None]:
                return (v[0], v[1], v[2])
            rules.append(CoverageRule(team, loc or None, wk, on, tri(vals["target"]), tri(vals["min"]), tri(vals["max"]),
                                      f"{ws.title}!row {r_idx}"))
        except CellError as exc:
            issues.append(RowIssue(ws.title, r_idx, "Coverage", "ERROR", str(exc)))
    return CoverageTable(tuple(rules)), issues


_HIST = {
    "employeeid": "id", "empid": "id", "id": "id",
    "weekstart": "week", "previousweekstart": "week", "lastweekstart": "week",
    "shift": "shift", "previousshift": "shift", "lastshift": "shift", "weeklyshift": "shift",
    "phase": "phase", "s1count": "c0", "s2count": "c1", "s3count": "c2",
    "s1weeks": "c0", "s2weeks": "c1", "s3weeks": "c2",
    "lastshiftend": "end", "lastend": "end", "lastactualend": "end", "anchor": "anchor",
}


def _read_history(ws, limits, tz_name: str):
    rows = _read_rows(ws, limits)
    issues: list[RowIssue] = []
    recs: dict[str, HistoryRecord] = {}
    if not rows:
        return RotationHistory(), issues
    hdr: dict[str, int] = {}
    for i, c in enumerate(rows[0]):
        k = _HIST.get(norm_header(c.value))
        if k and k not in hdr:
            hdr[k] = i
    for need in ("id", "week", "shift"):
        if need not in hdr:
            issues.append(RowIssue(ws.title, 1, need, "ERROR", f"Rotation History needs an Employee ID, Week Start and Shift column (missing: {need})."))
            return RotationHistory(), issues
    tz = get_tz(tz_name)
    for r_idx, row in enumerate(rows[1:], start=2):
        if not any(c.value not in (None, "") for c in row):
            continue
        try:
            eid = cell_text(_cell(row, hdr["id"]))
            if not eid:
                raise CellError("Employee ID is required")
            wk = parse_date(_cell(row, hdr["week"]).value)
            if wk.weekday() != 0:
                raise CellError(f"Week Start {wk} is not a Monday")
            sh = parse_shift(cell_text(_cell(row, hdr["shift"])))
            counts = tuple(parse_nonneg_int(_cell(row, hdr.get(f"c{i}"))) or 0 for i in range(3))
            phase = parse_nonneg_int(_cell(row, hdr.get("phase")))
            last_end = None
            if "end" in hdr and _cell(row, hdr["end"]).value not in (None, ""):
                last_end = parse_datetime(_cell(row, hdr["end"]).value)
                if last_end.tzinfo is None:
                    last_end = last_end.replace(tzinfo=tz)
            anchor = None
            if "anchor" in hdr and _cell(row, hdr["anchor"]).value not in (None, ""):
                anchor = parse_date(_cell(row, hdr["anchor"]).value)
            rec = HistoryRecord(eid, wk, sh, phase, counts, last_end, anchor, f"{ws.title}!row {r_idx}")  # type: ignore[arg-type]
        except CellError as exc:
            issues.append(RowIssue(ws.title, r_idx, "History", "ERROR", str(exc)))
            continue
        old = recs.get(eid)
        if old is None or rec.week_start > old.week_start:
            recs[eid] = rec
        elif rec.week_start == old.week_start and rec.shift != old.shift:
            issues.append(RowIssue(ws.title, r_idx, "Shift", "ERROR",
                                   f"Conflicting history for {eid}, week {wk}: {old.shift.value} vs {rec.shift.value}."))
    return RotationHistory(recs), issues


_APPROVED = {"leave", "approved", "approvedleave", "al", "lv", "onleave", "sick", "vacation", "annualleave"}
_IGNORED = {"pending", "rejected", "denied", "cancelled", "requested"}


def _apply_availability(ws, limits, employees: list[Employee]):
    rows = _read_rows(ws, limits)
    issues: list[RowIssue] = []
    if not rows:
        return employees, 0, issues
    hdr: dict[str, int] = {}
    for i, c in enumerate(rows[0]):
        key = {"employeeid": "id", "empid": "id", "id": "id", "date": "start", "startdate": "start", "from": "start",
               "enddate": "end", "to": "end", "status": "status", "approved": "approved"}.get(norm_header(c.value))
        if key and key not in hdr:
            hdr[key] = i
    if "id" not in hdr or "start" not in hdr:
        issues.append(RowIssue(ws.title, 1, "Availability", "ERROR", "Availability needs Employee ID and Date/Start Date columns."))
        return employees, 0, issues
    by_id = {e.employee_id: e for e in employees}
    extra: dict[str, set[date]] = {}
    used = 0
    for r_idx, row in enumerate(rows[1:], start=2):
        if not any(c.value not in (None, "") for c in row):
            continue
        try:
            eid = cell_text(_cell(row, hdr["id"]))
            status = norm_header(cell_text(_cell(row, hdr.get("status")))) or "leave"
            appr = norm_header(cell_text(_cell(row, hdr.get("approved")))) if "approved" in hdr else "yes"
            if status in _IGNORED or appr in ("no", "n", "false", "0", "pending", "rejected"):
                issues.append(RowIssue(ws.title, r_idx, "Status", "WARNING", f"Not approved ({status}); ignored."))
                continue
            if status not in _APPROVED:
                issues.append(RowIssue(ws.title, r_idx, "Status", "WARNING", f"Unknown status '{status}'; ignored."))
                continue
            if eid not in by_id:
                issues.append(RowIssue(ws.title, r_idx, "Employee ID", "WARNING", f"Unknown employee '{eid}'; ignored."))
                continue
            a = parse_date(_cell(row, hdr["start"]).value)
            b = parse_date(_cell(row, hdr["end"]).value) if "end" in hdr and _cell(row, hdr["end"]).value not in (None, "") else a
            if b < a or (b - a).days > 400:
                raise CellError("invalid date range")
            for off in range((b - a).days + 1):
                extra.setdefault(eid, set()).add(date.fromordinal(a.toordinal() + off))
            used += 1
        except CellError as exc:
            issues.append(RowIssue(ws.title, r_idx, "Availability", "ERROR", str(exc)))
    out = [replace(e, leave_dates=e.leave_dates | frozenset(extra[e.employee_id])) if e.employee_id in extra else e
           for e in employees]
    return out, used, issues


__all__ = ["inspect_workbook", "import_workbook", "default_options", "ImportOptions", "ImportResult", "RowIssue",
           "WorkbookInspection", "SheetInfo", "UnsafeWorkbookError", "datetime"]
