"""Actionable diagnostics and validation issue records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from ..domain.policies import FridayMode, RotationMode, SchedulingPolicy, WeekendPolicy


class Severity(str, Enum):
    ERROR = "ERROR"  # hard rule broken - roster is invalid
    WARNING = "WARNING"  # allowed but needs attention / acknowledgement
    INFO = "INFO"


@dataclass(frozen=True)
class Diagnostic:
    severity: Severity
    code: str
    message: str
    hint: str = ""


@dataclass(frozen=True)
class Issue:
    """A validator finding, attached to an employee / date / group where relevant."""

    severity: Severity
    code: str
    message: str
    employee_id: str = ""
    on_date: date | None = None
    group: str = ""


@dataclass(frozen=True)
class SoftGap:
    """Soft staffing target miss (not a hard error)."""

    group: str
    on_date: date
    shift: str
    target: int
    actual: int

    @property
    def gap(self) -> int:
        return self.target - self.actual


def policy_conflict_diagnostics(policy: SchedulingPolicy) -> list[Diagnostic]:
    """Explain the Friday-S2 / weekend / rotation conflict for the chosen policy BEFORE generating."""
    out: list[Diagnostic] = []
    if policy.weekend_policy == WeekendPolicy.STRICT_CALENDAR:
        if policy.friday_mode == FridayMode.NONE:
            out.append(Diagnostic(
                Severity.WARNING, "FRIDAY_S2_PROHIBITED",
                "Strict calendar weekend: a Friday S2 shift ends Saturday 00:30 and touches the weekend, so S2 is "
                "prohibited in every week that contains a worked Friday. A whole S2 week is therefore infeasible.",
                "Choose 'Alternate Friday evening timing' or 'Friday exemption' to allow S2 weeks, or accept that "
                "only S1/S3 can be rostered in Friday-containing weeks.",
            ))
            if policy.rotation_mode == RotationMode.STRICT_CYCLE:
                out.append(Diagnostic(
                    Severity.ERROR, "STRICT_CYCLE_NEEDS_S2",
                    "Strict S1->S2->S3 rotation needs every employee to work S2 once in three weeks, which strict "
                    "calendar weekend (no Friday exception) forbids.",
                    "Switch rotation to FLEXIBLE_FAIR or select a Friday S2 alternate/exemption rule.",
                ))
        elif policy.friday_mode == FridayMode.ALTERNATE:
            out.append(Diagnostic(
                Severity.INFO, "FRIDAY_ALT",
                f"Friday S2 is shown as S2A and ends {policy.friday_alt_end:%H:%M} on Friday (shorter than the "
                "standard 9h15m shift). This is an explicit, approved exception and is listed in the export.",
            ))
        else:
            out.append(Diagnostic(
                Severity.INFO, "FRIDAY_EXEMPT",
                "Friday S2 coverage is exempted: employees on S2 are shown as XO (approved exception off) on Fridays. "
                "Their working-day total is lower than the number of weekdays; Friday S2 coverage will show gaps.",
            ))
    elif policy.weekend_policy == WeekendPolicy.ROSTER_DATE:
        out.append(Diagnostic(
            Severity.WARNING, "ROSTER_DATE_CARRYOVER",
            "Roster-date weekend: Saturday/Sunday cells are WO, but a Friday S2 shift ends Saturday 00:30. "
            "This is NOT a fully work-free Saturday. Acknowledgement is required.",
        ))
    return out
