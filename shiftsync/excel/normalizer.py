"""Cell/row normalization helpers shared by the reader (pure functions, unit-testable)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from ..domain.policies import (
    AnchorStrategy,
    FridayMode,
    PoolBy,
    RotationMode,
    SchedulingPolicy,
    Strategy,
    WeekendPolicy,
)
from ..domain.shift import ALL_SHIFTS, Shift


@dataclass(frozen=True)
class RawCell:
    value: object = None
    is_formula: bool = False
    fmt: str = "General"


def norm_header(text: object) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


FIELD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "id": ("employeeid", "empid", "id", "employeeno", "empno", "employeenumber", "staffid", "staffno", "emp#", "employeecode"),
    "name": ("employeename", "name", "empname", "fullname", "employee", "staffname"),
    "team": ("team", "teamname", "department", "dept", "squad", "group"),
    "location": ("location", "city", "site", "office", "branch", "base"),
    "allowed": ("allowedshifts", "allowedshift", "eligibleshifts", "shiftsallowed"),
    "fixed": ("fixedshift", "fixed"),
    "start": ("startdate", "joiningdate", "dateofjoining", "joindate", "activefrom"),
    "end": ("enddate", "lastworkingdate", "leavingdate", "exitdate", "activeto"),
    "active": ("active", "isactive", "status", "activestatus"),
    "leave": ("leavedates", "approvedleave", "approvedleavedates", "leave"),
    "phone": ("phonenumber", "phone", "phoneno", "mobilenumber", "mobile", "mobileno", "contactnumber", "contactno", "contact", "cell"),
}
FIELD_LABELS = {
    "id": "Employee ID", "name": "Employee Name", "team": "Team", "location": "Location",
    "allowed": "Allowed Shifts", "fixed": "Fixed Shift", "start": "Start Date", "end": "End Date",
    "active": "Active", "leave": "Leave Dates", "phone": "Phone Number",
}
REQUIRED_FIELDS = ("name", "team")


def detect_mapping(headers: list[object]) -> dict[str, int | None]:
    normed = [norm_header(h) for h in headers]
    out: dict[str, int | None] = {}
    taken: set[int] = set()
    for fld, syns in FIELD_SYNONYMS.items():
        idx = None
        for syn in syns:  # earlier synonyms are stronger matches
            for i, h in enumerate(normed):
                if h == syn and i not in taken:
                    idx = i
                    break
            if idx is not None:
                break
        out[fld] = idx
        if idx is not None:
            taken.add(idx)
    return out


class CellError(ValueError):
    pass


def cell_text(c: RawCell) -> str:
    """Text of a cell; formula cells are never trusted."""
    if c.is_formula:
        raise CellError("formula-based value (formulas are never evaluated; enter the plain value)")
    v = c.value
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return _pad_number(str(v), c.fmt)
    if isinstance(v, float):
        if v == int(v):
            return _pad_number(str(int(v)), c.fmt)
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, date):
        return v.isoformat()
    s = str(v).replace(" ", " ").strip()
    if len(s) > 1 and s[0] == "'" and s[1] in "=+-@":  # undo our own export neutralisation
        s = s[1:]
    return s


def _pad_number(digits: str, fmt: str) -> str:
    """Excel formats like 000123 keep leading zeros visually; restore them for numeric IDs."""
    if fmt and re.fullmatch(r"0{2,}", fmt):
        return digits.zfill(len(fmt))
    return digits


def check_injection(text: str) -> str | None:
    if text.startswith("="):
        return "starts with '=' (possible formula) - rejected"
    return None


def parse_shift(text: str) -> Shift:
    t = text.strip().upper().replace(" ", "")
    m = {"S1": Shift.S1, "1": Shift.S1, "S2": Shift.S2, "2": Shift.S2, "S3": Shift.S3, "3": Shift.S3,
         "GENERAL": Shift.S1, "EVENING": Shift.S2, "NIGHT": Shift.S3}
    if t not in m:
        raise CellError(f"unknown shift '{text}' (use S1, S2 or S3)")
    return m[t]


def parse_shift_list(text: str) -> frozenset[Shift]:
    if not text.strip():
        return ALL_SHIFTS
    parts = [p for p in re.split(r"[,;/|\s]+", text.strip()) if p]
    out = frozenset(parse_shift(p) for p in parts)
    if not out:
        raise CellError("empty allowed shift list")
    return out


def parse_bool(text: str) -> bool:
    t = text.strip().lower()
    if t in ("", "y", "yes", "true", "1", "active", "a"):
        return True
    if t in ("n", "no", "false", "0", "inactive", "i", "left", "resigned", "terminated"):
        return False
    raise CellError(f"cannot read '{text}' as Yes/No")


_DATE_FORMATS = ("%Y-%m-%d", "%d-%b-%Y", "%d %b %Y", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d")


def parse_date(v: object) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) and not isinstance(v, bool):  # Excel serial number
        return (datetime(1899, 12, 30) + timedelta(days=float(v))).date()
    s = str(v).strip()
    for f in _DATE_FORMATS:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            continue
    raise CellError(f"unreadable date '{s}' (use YYYY-MM-DD)")


def parse_datetime(v: object) -> datetime:
    if isinstance(v, datetime):
        return v
    if isinstance(v, date):
        return datetime.combine(v, time.min)
    s = str(v).strip()
    for f in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M",
              "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(s, f)
        except ValueError:
            continue
    raise CellError(f"unreadable timestamp '{s}' (use YYYY-MM-DD HH:MM)")


def parse_date_list(c: RawCell) -> frozenset[date]:
    """Approved leave: a single date cell, or text 'a, b, 2026-01-05..2026-01-09, 2026-02-01 to 2026-02-03'."""
    if c.is_formula:
        raise CellError("formula-based value")
    v = c.value
    if v is None or (isinstance(v, str) and not v.strip()):
        return frozenset()
    if isinstance(v, (datetime, date)):
        return frozenset({parse_date(v)})
    out: set[date] = set()
    for part in re.split(r"[,;\n]+", str(v)):
        part = part.strip()
        if not part:
            continue
        m = re.split(r"\s*(?:\.\.|\bto\b|–|—|→)\s*", part)
        if len(m) == 2:
            a, b = parse_date(m[0]), parse_date(m[1])
            if b < a:
                raise CellError(f"leave range ends before it starts: '{part}'")
            if (b - a).days > 400:
                raise CellError(f"leave range too long: '{part}'")
            out.update(a + timedelta(days=i) for i in range((b - a).days + 1))
        else:
            out.add(parse_date(part))
    return frozenset(out)


def parse_nonneg_int(c: RawCell) -> int | None:
    if c.is_formula:
        raise CellError("formula-based value")
    v = c.value
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    try:
        f = float(str(v).strip())
    except ValueError as exc:
        raise CellError(f"'{v}' is not a number") from exc
    if f != int(f) or f < 0:
        raise CellError(f"'{v}' must be a non-negative whole number")
    return int(f)


# ------------------------------------------------------------ policy rows
def policy_from_pairs(pairs: list[tuple[str, str]]) -> tuple[SchedulingPolicy, list[str]]:
    """Build a policy from Key/Value rows. The roster-date acknowledgement is NEVER loaded from a file."""
    pol = SchedulingPolicy()
    problems: list[str] = []
    kv = {norm_header(k): str(v).strip() for k, v in pairs if k}
    def enum(cls, key, attr):
        nonlocal pol
        raw = kv.get(norm_header(key), "")
        if raw:
            try:
                pol = pol.with_(**{attr: cls(raw.upper().replace(" ", "_"))})
            except ValueError:
                problems.append(f"Policy '{key}': unknown value '{raw}'")
    enum(WeekendPolicy, "weekend_policy", "weekend_policy")
    enum(FridayMode, "friday_mode", "friday_mode")
    enum(RotationMode, "rotation_mode", "rotation_mode")
    enum(AnchorStrategy, "anchor_strategy", "anchor_strategy")
    enum(PoolBy, "pool_by", "pool_by")
    enum(Strategy, "strategy", "strategy")
    raw = kv.get("overflowshift", "")
    if raw:
        try:
            pol = pol.with_(overflow_shift=parse_shift(raw))
        except CellError as exc:
            problems.append(f"Policy 'overflow_shift': {exc}")
    for key, attr in (("minresthours", "min_rest_hours"), ("maxweeklyhours", "max_weekly_hours")):
        raw = kv.get(key, "")
        if raw:
            try:
                pol = pol.with_(**{attr: float(raw)})
            except ValueError:
                problems.append(f"Policy '{attr}': '{raw}' is not a number")
        elif key in kv:
            pol = pol.with_(**{attr: None})
    raw = kv.get("anchordate", "")
    if raw:
        try:
            pol = pol.with_(anchor_date=parse_date(raw))
        except CellError as exc:
            problems.append(f"Policy 'anchor_date': {exc}")
    raw = kv.get("fridayaltend", "")
    if raw:
        try:
            h, m = raw.split(":")[:2]
            pol = pol.with_(friday_alt_end=time(int(h), int(m)))
        except (ValueError, TypeError):
            problems.append(f"Policy 'friday_alt_end': '{raw}' must be HH:MM")
    if kv.get("timezone"):
        pol = pol.with_(timezone=kv["timezone"])
    raw = kv.get("repeatexceptions", "")
    if raw:
        pol = pol.with_(repeat_exceptions=frozenset(p.strip() for p in re.split(r"[,;]", raw) if p.strip()))
    return pol, problems
