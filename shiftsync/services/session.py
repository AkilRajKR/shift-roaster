"""In-memory session state. Nothing here is ever written to disk: closing the app discards it."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path

from ..domain.policies import SchedulingPolicy
from ..excel.reader import ImportOptions, ImportResult, WorkbookInspection
from ..scheduling.calendar_utils import MAX_YEAR, MIN_YEAR, add_months
from .generate import GenerateRequest, GenerationResult


@dataclass
class Session:
    path: Path | None = None
    inspection: WorkbookInspection | None = None
    options: ImportOptions | None = None
    imported: ImportResult | None = None
    year: int = field(default_factory=lambda: date.today().year)
    month: int = field(default_factory=lambda: date.today().month)
    policy: SchedulingPolicy = field(default_factory=SchedulingPolicy)
    result: GenerationResult | None = None
    _gen_for: tuple[int, int] | None = None
    _gen_policy: SchedulingPolicy | None = None
    _gen_fingerprint: str = ""
    _gen_employees: list | None = None
    soft_gap_ack: bool = False
    saved_path: Path | None = None
    unsaved: bool = False

    # ---------------------------------------------------------------- input
    def load_import(self, path: Path, inspection: WorkbookInspection, options: ImportOptions,
                    imported: ImportResult) -> None:
        self.path, self.inspection, self.options, self.imported = Path(path), inspection, options, imported
        if imported.policy is not None and imported.policy_found:
            ack = self.policy.acknowledge_roster_date_carryover
            self.policy = imported.policy.with_(acknowledge_roster_date_carryover=False if not ack else ack)
        self.clear_result()

    def clear_result(self) -> None:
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

    def attach_result(self, res: GenerationResult) -> None:
        self.result = res
        if res.roster is not None:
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

    def replace_roster(self, roster, report) -> None:
        """Manual override accepted: swap the canonical roster (still unsaved)."""
        assert self.result is not None
        self.result.roster, self.result.report = roster, report
        self.unsaved = True
        self.soft_gap_ack = False

    def mark_saved(self, path: Path) -> None:
        self.saved_path = Path(path)
        self.unsaved = False

    @property
    def has_unsaved_roster(self) -> bool:
        return bool(self.result and self.result.roster is not None and self.unsaved)
