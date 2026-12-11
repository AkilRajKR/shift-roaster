"""Session state. The working roster lives in memory; saving it to the local history (`HistoryStore`) or exporting it to
Excel are the only ways it reaches the disk, and both are explicit."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from ..domain.policies import RotationHistory, SchedulingPolicy, WeekendPolicy
from ..domain.roster import Roster
from ..excel.reader import ImportOptions, ImportResult, WorkbookInspection
from ..scheduling.calendar_utils import MAX_YEAR, MIN_YEAR, add_months
from ..scheduling.validator import ValidationReport
from .generate import GenerateRequest, GenerationResult
from .history_store import HistoryStore, SavedMeta
from .report import ReportMemo


def add_date_month(d: date) -> date:
    y, m = add_months(d.year, d.month, 1)
    return date(y, m, 1)


def default_policy() -> SchedulingPolicy:
    """App default: roster-date weekend (a Friday S2 shift runs to Saturday 00:30 and that half hour is counted in the
    shift), organisational 11 h rest and a 48 h weekly cap so nobody is planned for extra work. Changeable in Settings."""
    return SchedulingPolicy(weekend_policy=WeekendPolicy.ROSTER_DATE, acknowledge_roster_date_carryover=True,
                            max_weekly_hours=48.0)


@dataclass(frozen=True)
class LeaveOutcome:
    mode: str  # in-place | regenerated | rejected
    ok: bool
    teams: list[str]
    reasons: list[str]


class HistoryConflict(Exception):
    """A different saved roster already exists for this month; the caller must confirm replacing it."""

    def __init__(self, meta: SavedMeta) -> None:
        super().__init__(f"A saved roster for {meta.label} already exists.")
        self.meta = meta


@dataclass
class Session:
    path: Path | None = None
    inspection: WorkbookInspection | None = None
    options: ImportOptions | None = None
    imported: ImportResult | None = None
    year: int = field(default_factory=lambda: date.today().year)
    month: int = field(default_factory=lambda: date.today().month)
    policy: SchedulingPolicy = field(default_factory=lambda: default_policy())
    result: GenerationResult | None = None
    _gen_for: tuple[int, int] | None = None
    _gen_policy: SchedulingPolicy | None = None
    _gen_fingerprint: str = ""
    _gen_employees: list | None = None
    soft_gap_ack: bool = False
    saved_path: Path | None = None
    unsaved: bool = False
    dropped_overrides: list = field(default_factory=list)
    _undo: list = field(default_factory=list)
    _redo: list = field(default_factory=list)
    _cache: dict = field(default_factory=dict)
    store: HistoryStore = field(default_factory=HistoryStore)
    saved_roster: Roster | None = None  # the Roster object last written to history (identity = "nothing changed since")
    from_history: bool = False  # the working roster was opened from a saved month
    prev_roster: Roster | None = None  # last month's roster kept in memory by "Next month"
    _memo: ReportMemo | None = field(default=None)
    _prev_cache: dict = field(default_factory=dict)  # (year, month) -> previous roster read from history (not edit-dependent)

    # ---------------------------------------------------------------- input
    def load_import(self, path: Path, inspection: WorkbookInspection, options: ImportOptions,
                    imported: ImportResult) -> None:
        self.path, self.inspection, self.options, self.imported = Path(path), inspection, options, imported
        if imported.policy is not None and imported.policy_found:
            ip, cur = imported.policy, self.policy
            if ip.weekend_policy is None:  # the workbook leaves the weekend choice open: keep the current choice
                ip = ip.with_(weekend_policy=cur.weekend_policy, friday_mode=cur.friday_mode,
                              acknowledge_roster_date_carryover=cur.acknowledge_roster_date_carryover)
            elif ip.weekend_policy == WeekendPolicy.ROSTER_DATE:
                ip = ip.with_(acknowledge_roster_date_carryover=cur.acknowledge_roster_date_carryover)
            if ip.max_weekly_hours is None:
                ip = ip.with_(max_weekly_hours=cur.max_weekly_hours)
            self.policy = ip
        self.clear_result()

    def clear_result(self) -> None:
        self.from_history = False
        self.saved_roster = None
        self.result = None
        self._gen_for = None
        self._gen_policy = None
        self.soft_gap_ack = False
        self.unsaved = False
        self.saved_path = None

    def update_employee(self, employee_id: str, **changes) -> None:
        """Per-person adjustments (fixed shift, employment dates, leave). Marks an existing roster stale."""
        if self.imported is None:
            raise ValueError("Import a workbook first.")
        for i, e in enumerate(self.imported.employees):
            if e.employee_id == employee_id:
                self.imported.employees[i] = replace(e, **changes)
                return
        raise KeyError(employee_id)

    def fix_import(self):
        """One-click repair of the imported workbook (see services.repair). Returns the RepairReport."""
        from .repair import fix_import
        if self.imported is None:
            raise ValueError("Import a workbook first.")
        self.imported, report = fix_import(self.imported)
        self._cache.clear()
        return report

    def start_new(self) -> None:
        """Begin again from step 1. Month and policy are kept so the next run needs fewer clicks."""
        self.path = self.inspection = self.options = self.imported = None
        self.clear_result()
        self._gen_employees = None

    # ------------------------------------------------------------ month/policy
    def set_month(self, year: int, month: int) -> None:
        if not (MIN_YEAR <= year <= MAX_YEAR and 1 <= month <= 12):
            raise ValueError("Month/year outside the supported range")
        self.year, self.month = year, month

    def shift_month(self, delta: int) -> None:
        y, m = add_months(self.year, self.month, delta)
        self.set_month(y, m)

    def set_policy(self, policy: SchedulingPolicy) -> None:
        self.policy = policy

    # --------------------------------------------------------------- results
    def build_request(self) -> GenerateRequest:
        if self.imported is None:
            raise ValueError("Import a workbook first.")
        return GenerateRequest(list(self.imported.employees), self.year, self.month, self.policy,
                               self.imported.coverage, self.imported.history, self.imported.source_name)

    def attach_result(self, res: GenerationResult, *, keep_overrides: bool = True) -> None:
        """Adopt a fresh result. Manual overrides of the previous roster (same month) are re-applied when still valid;
        the ones that no longer pass the hard rules are listed in `dropped_overrides` instead of being lost silently."""
        from .ops import apply_changes
        prev = self.result.roster if self.result else None
        regen_snapshot = None
        if (prev is not None and res.roster is not None and self.result is not None and self.result.report is not None
                and (prev.info.year, prev.info.month) == (res.roster.info.year, res.roster.info.month)):
            # regenerating the same month: Undo must bring the previous roster (and the inputs it was built from) back
            regen_snapshot = (prev, self.result.report, False,
                              tuple(self._gen_employees) if self._gen_employees is not None else prev.employees,
                              prev.coverage)
        self.result = res
        self.dropped_overrides = []
        self._undo.clear()
        self._redo.clear()
        self._cache.clear()
        self.from_history = False
        if regen_snapshot is not None:
            self._undo.append(regen_snapshot)
        if res.roster is not None:
            if keep_overrides and prev is not None and prev.overrides and (prev.info.year, prev.info.month) == (
                    res.roster.info.year, res.roster.info.month):
                cur = res.roster
                for o in prev.overrides:
                    if o.employee_id not in cur.codes:
                        self.dropped_overrides.append(o)
                        continue
                    cand, _ = apply_changes(cur, [(o.employee_id, o.week_start, o.shift)], o.reason)
                    if cand is None:
                        self.dropped_overrides.append(o)
                    else:
                        cur = cand
                if cur is not res.roster:
                    from ..scheduling.validator import validate_roster
                    res.roster, res.report = cur, validate_roster(cur)
            self._gen_for = (self.year, self.month)
            self._gen_policy = self.policy
            self._gen_employees = list(self.imported.employees) if self.imported else None
            self.unsaved = True
            self.soft_gap_ack = False
            self.saved_path = None

    @property
    def roster(self):
        return self.result.roster if self.result else None

    @property
    def is_stale(self) -> bool:
        if self.result is None or self.result.roster is None:
            return False
        if self.imported is not None and self._gen_employees is not None and self._gen_employees != self.imported.employees:
            return True
        return self._gen_for != (self.year, self.month) or self._gen_policy != self.policy

    @property
    def can_export(self) -> bool:
        return bool(self.result and self.result.ok and not self.is_stale)

    @property
    def needs_soft_ack(self) -> bool:
        return bool(self.result and self.result.report and self.result.report.soft_gaps and not self.soft_gap_ack)

    def _snapshot(self):
        imp = self.imported
        assert self.result is not None
        return (self.result.roster, self.result.report, self.soft_gap_ack,
                tuple(imp.employees) if imp else None, imp.coverage if imp else None)

    def _restore(self, snap) -> None:
        roster, report, _ack, emps, cov = snap
        self._set(roster, report)
        if self.imported is not None and emps is not None:
            self.imported.employees[:] = list(emps)
            self.imported.coverage = cov
            self._gen_employees = list(emps)

    def _push_undo(self) -> None:
        assert self.result is not None
        self._undo.append(self._snapshot())
        del self._undo[:-50]
        self._redo.clear()

    def replace_roster(self, roster, report) -> None:
        """A validated change was accepted: keep the previous state for Undo, swap the canonical roster."""
        assert self.result is not None
        self._push_undo()
        self._set(roster, report)

    def _set(self, roster, report) -> None:
        assert self.result is not None
        self.result.roster, self.result.report = roster, report
        self.unsaved = True
        self.soft_gap_ack = False
        self._cache.clear()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo or self.result is None:
            return False
        self._redo.append(self._snapshot())
        self._restore(self._undo.pop())
        return True

    def redo(self) -> bool:
        if not self._redo or self.result is None:
            return False
        self._undo.append(self._snapshot())
        self._restore(self._redo.pop())
        return True

    def _sync_leave_to_import(self) -> None:
        """Leave edited on the roster is mirrored into the imported employees so the roster does not become 'stale'."""
        r = self.roster
        if r is None or self.imported is None:
            return
        by = {e.employee_id: e for e in r.employees}
        self.imported.employees[:] = [replace(e, leave_dates=by[e.employee_id].leave_dates) if e.employee_id in by else e
                                      for e in self.imported.employees]
        self._gen_employees = list(self.imported.employees)

    # ----------------------------------------------------- roster-level operations
    def apply_leave(self, employee_ids, dates, *, remove: bool = False):
        """Leave on the roster without regenerating it; returns the validation report (None roster = rejected)."""
        from .ops import apply_leave
        assert self.result is not None and self.result.roster is not None
        cand, rep = apply_leave(self.result.roster, employee_ids, dates, remove=remove)
        if cand is not None:
            self.replace_roster(cand, rep)
            self._sync_leave_to_import()
        return cand, rep

    def apply_leave_smart(self, employee_ids, dates, *, remove: bool = False) -> LeaveOutcome:
        """Leave with minimal recalculation: edit the roster in place; if the hard rules refuse that (e.g. a whole week of
        leave breaks rotation continuity), widen to the affected team only. Nothing is committed unless it validates."""
        assert self.result is not None and self.result.roster is not None and self.imported is not None
        ids, days = set(employee_ids), set(dates)
        cand, rep = self.apply_leave(ids, days, remove=remove)
        if cand is not None:
            return LeaveOutcome("in-place", True, [], [])
        old = list(self.imported.employees)
        pre = self._snapshot()  # state before the leave is written into the employee list (what Undo returns to)
        self.imported.employees[:] = [replace(e, leave_dates=(e.leave_dates - days) if remove else (e.leave_dates | days))
                                      if e.employee_id in ids else e for e in old]
        out = self.regenerate_affected(ids, pre=pre)
        ok = out.result.roster is not None and out.result.report is not None and out.result.report.ok
        if not ok:
            self.imported.employees[:] = old  # roll the change back; the roster was never replaced
            why = [i.message for i in (out.result.report.errors if out.result.report else [])][:3]
            return LeaveOutcome("rejected", False, out.affected_teams, why or [str(out.result.status)])
        return LeaveOutcome("regenerated", True, out.affected_teams, [])

    def apply_edit(self, *, changes=(), leave_add=None, leave_remove=None, reason: str = ""):
        """Shift and leave edits from the roster grid, validated together; committed (with Undo) only if valid."""
        from .ops import apply_edit
        assert self.result is not None and self.result.roster is not None
        cand, rep = apply_edit(self.result.roster, changes=changes, leave_add=leave_add, leave_remove=leave_remove,
                               reason=reason)
        if cand is not None:
            self.replace_roster(cand, rep)
            self._sync_leave_to_import()
        return cand, rep

    def apply_changes(self, changes, reason: str):
        from .ops import apply_changes
        assert self.result is not None and self.result.roster is not None
        cand, rep = apply_changes(self.result.roster, changes, reason)
        if cand is not None:
            self.replace_roster(cand, rep)
        return cand, rep

    def regenerate_affected(self, employee_ids, pre=None):
        """Incremental scheduling: only the teams of the given employees are rescheduled; overrides are kept if valid."""
        from .ops import regenerate_affected
        assert self.result is not None and self.result.roster is not None and self.imported is not None
        out = regenerate_affected(self.result.roster, list(self.imported.employees), self.build_request(), employee_ids)
        if out.result.roster is not None and out.result.report is not None and out.result.report.ok:
            if pre is not None:
                self._undo.append(pre)
                del self._undo[:-50]
                self._redo.clear()
                self._set(out.result.roster, out.result.report)
            else:
                self.replace_roster(out.result.roster, out.result.report)
            self._gen_employees = list(self.imported.employees)
            self.dropped_overrides = out.dropped_overrides
        return out

    def what_if(self, scenario):
        """Run a scenario on a copy; the approved roster and imported data are untouched."""
        from .whatif import run_what_if
        assert self.result is not None and self.result.roster is not None and self.result.report is not None
        assert self.imported is not None
        return run_what_if(self.result.roster, self.result.report, list(self.imported.employees), self.build_request(),
                           scenario)

    def apply_what_if(self, wr) -> None:
        """Adopt an explored scenario as the new approved roster (with Undo)."""
        assert wr.ok and wr.roster is not None and wr.report is not None and self.imported is not None
        self._push_undo()  # snapshot BEFORE the employee list / coverage change
        self.imported.employees[:] = wr.employees
        if wr.coverage is not None:
            self.imported.coverage = wr.coverage
        self._set(wr.roster, wr.report)
        self._gen_employees = list(self.imported.employees)

    def smart_fixes(self):
        """Cached Smart Fix recommendations for the current roster (cleared by any change)."""
        from .insights import smart_fix
        if "fix" not in self._cache and self.roster is not None:
            self._cache["fix"] = smart_fix(self.roster, baseline=self.result.report if self.result else None)
        return self._cache.get("fix", [])

    # ------------------------------------------------------------- next month
    def next_month_plan(self):
        """One-click carry-forward: history, employees, coverage and policy stay; expired leave is dropped; month +1.
        Returns what changed so the user can review additions/removals before generating."""
        if self.imported is None or self.roster is None:
            raise ValueError("Generate a roster first; the next month continues from it.")
        y, m = add_months(self.roster.info.year, self.roster.info.month, 1)
        return self.plan_month(y, m)

    def plan_month(self, y: int, m: int) -> dict:
        """Prepare any month from the current roster: the employees are kept, expired leave is dropped and the rotation
        history continues from the roster of the month before (this session's roster, else the saved one).
        When no roster exists for the month before, rotation starts fresh and the result says so."""
        from .analytics import next_history
        if self.imported is None or self.roster is None:
            raise ValueError("Generate a roster first; the next month continues from it.")
        cur = self.roster
        first = date(y, m, 1)
        before = add_months(y, m, -1)
        src = self.history_source(y, m)
        kept, dropped_leave, ending, starting = [], 0, [], []
        for e in self.imported.employees:
            fut = frozenset(d for d in e.leave_dates if d >= first)
            dropped_leave += len(e.leave_dates) - len(fut)
            if e.end_date and e.end_date < first:
                ending.append(e.employee_id)
            if e.start_date and first <= e.start_date < add_date_month(first):
                starting.append(e.employee_id)
            kept.append(replace(e, leave_dates=fut))
        if src is not None:
            hist = RotationHistory({h.employee_id: h for h in next_history(src)})
            continuity = f"Rotation continues from {src.info.first:%B %Y}."
        else:
            hist = RotationHistory()
            continuity = (f"No roster exists for {date(*before, 1):%B %Y}, so rotation starts fresh "
                          "(it follows the fixed weekly anchor, so it stays consistent).")
        if (cur.info.year, cur.info.month) == before:
            self.prev_roster = cur
        self.imported = replace(self.imported, employees=kept, history=hist)
        self.set_month(y, m)
        self.clear_result()
        self._gen_employees = None
        return {"year": y, "month": m, "employees": len(kept), "expired_leave_days_dropped": dropped_leave,
                "ending": ending, "starting": starting, "history_records": len(hist), "continuity": continuity,
                "continues": src is not None}

    def history_source(self, y: int, m: int) -> Roster | None:
        """The roster month (y, m) continues from: the working roster if it is the month before, else a saved one."""
        before = add_months(y, m, -1)
        cur = self.roster
        if cur is not None and (cur.info.year, cur.info.month) == before:
            return cur
        return self.store.previous(y, m)

    def continuity_hint(self, y: int, m: int) -> str:
        src = self.history_source(y, m)
        if src is not None:
            return f"Rotation will continue from {src.info.first:%B %Y}."
        return (f"There is no roster for {date(*add_months(y, m, -1), 1):%B %Y}, so rotation starts fresh "
                "(it follows the fixed weekly anchor).")

    # ------------------------------------------------------------- history / states
    @property
    def roster_state(self) -> str:
        """none | imported | generated | historical  -- what the dashboard adapts to."""
        if self.roster is not None:
            return "historical" if self.from_history else "generated"
        return "imported" if self.imported is not None else "none"

    @property
    def save_state(self) -> str:
        """Unsaved (never saved to history) | Saved (identical to the stored record) | Modified (changed since)."""
        r = self.roster
        if r is None:
            return ""
        s = self.saved_roster
        if s is None or (s.info.year, s.info.month) != (r.info.year, r.info.month):
            return "Unsaved"
        return "Saved" if s is r else "Modified"

    def history_conflict(self) -> SavedMeta | None:
        """A stored roster for this month that this session did not create or open (replacing it needs confirmation)."""
        r = self.roster
        if r is None or not self.store.exists(r.info.year, r.info.month):
            return None
        if self.saved_roster is not None and (self.saved_roster.info.year, self.saved_roster.info.month) == (
                r.info.year, r.info.month):
            return None
        for m in self.store.list():
            if m.key == (r.info.year, r.info.month):
                return m
        return None

    def save_to_history(self, *, replace_existing: bool = False) -> SavedMeta:
        """Write the working roster to the local history. An earlier record of the same month is archived, not lost."""
        r, rep = self.roster, self.result.report if self.result else None
        if r is None or rep is None:
            raise ValueError("There is no roster to save.")
        c = self.history_conflict()
        if c is not None and not replace_existing:
            raise HistoryConflict(c)
        meta = self.store.save(r, rep)
        self.saved_roster = r
        self.unsaved = False
        self._prev_cache.clear()  # the saved months changed ...
        for k in [k for k in self._cache if isinstance(k, tuple) and k and k[0] == "report"]:
            del self._cache[k]  # ... and a report built without a comparison must be rebuilt
        return meta

    def open_from_history(self, year: int, month: int) -> ValidationReport:
        """Open a saved month for review, editing and export. The stored roster is re-validated independently."""
        sr, rep = self.store.load_validated(year, month)
        r = sr.roster
        self.path = self.inspection = self.options = None
        self.imported = ImportResult(employees=list(r.employees), issues=[], coverage=r.coverage, history=r.history,
                                     policy=r.policy, policy_found=True, meta={}, sha256="", source_name=r.source_name)
        self.policy = r.policy
        self.set_month(year, month)
        self.clear_result()
        self.result = GenerationResult("OK" if rep.ok else "INVALID", r, rep)
        self._undo.clear()
        self._redo.clear()
        self._cache.clear()
        self.dropped_overrides = []
        self._gen_for, self._gen_policy = (year, month), r.policy
        self._gen_employees = list(r.employees)
        self.soft_gap_ack = False
        self.unsaved = False
        self.saved_roster = r
        self.from_history = True
        self._prev_cache.clear()
        return rep

    def previous_roster(self):
        """The roster of the month before the working one (this session, else saved history), or None."""
        r = self.roster
        if r is None:
            return None
        before = add_months(r.info.year, r.info.month, -1)
        p = self.prev_roster
        if p is not None and (p.info.year, p.info.month) == before:
            return p
        key = (r.info.year, r.info.month)
        if key not in self._prev_cache:  # reading a saved month is slow for big rosters; it does not change with edits
            self._prev_cache[key] = self.store.previous(*key)
        return self._prev_cache[key]

    def monthly_report(self, flt=None):
        """The Monthly Report for the working roster. Cached until the roster changes; unchanged employees are not
        recomputed after an edit."""
        from .report import ReportFilter, build_report
        r, rep = self.roster, self.result.report if self.result else None
        if r is None or rep is None:
            return None
        flt = flt or ReportFilter()
        key = ("report", flt)
        if key not in self._cache:
            if self._memo is None:
                self._memo = ReportMemo()
            if "cov_rows" not in self._cache:
                from . import analytics
                self._cache["cov_rows"] = analytics.coverage_rows(r)
            self._cache[key] = build_report(r, rep, prev=self.previous_roster(), flt=flt, memo=self._memo,
                                            rows=self._cache["cov_rows"])
        return self._cache[key]

    def mark_saved(self, path: Path) -> None:
        self.saved_path = Path(path)
        self.unsaved = False

    @property
    def has_unsaved_roster(self) -> bool:
        return bool(self.result and self.result.roster is not None and self.unsaved)
