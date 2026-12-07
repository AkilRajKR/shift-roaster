"""Shift head-count allocation: balanced proposal and target filling (S1, then S2, then S3/overflow)."""

from __future__ import annotations

from ..domain.employee import Employee
from ..domain.policies import SchedulingPolicy
from ..domain.roster import Group
from ..domain.shift import SHIFT_ORDER, Shift


def balanced_counts(n: int) -> tuple[int, int, int]:
    """n//3 each; the remainder goes to S1 first, then S2 (documented allocation priority)."""
    if n < 0:
        raise ValueError("negative head-count")
    base, rem = divmod(n, 3)
    counts = [base, base, base]
    for i in range(rem):
        counts[i] += 1
    return counts[0], counts[1], counts[2]


def fill_by_targets(n: int, targets: tuple[int | None, int | None, int | None], overflow: Shift) -> tuple[int, int, int]:
    """Fill S1, then S2, then S3 up to explicit targets; residual employees go to the overflow shift."""
    left = n
    out = [0, 0, 0]
    for s in SHIFT_ORDER:
        t = targets[s.idx]
        if t is None:
            continue
        take = min(left, t)
        out[s.idx] = take
        left -= take
    out[overflow.idx] += left
    return out[0], out[1], out[2]


def proposal_for_group(group: Group, policy: SchedulingPolicy) -> dict[str, object]:
    n = len(group.employees)
    s1, s2, s3 = balanced_counts(n)
    return {
        "team": group.team,
        "location": group.location,
        "employees": n,
        "S1": s1,
        "S2": s2,
        "S3": s3,
        "note": uncoverable_note(n),
    }


def uncoverable_note(n: int) -> str:
    if n <= 2:
        return f"Team of {n} cannot cover all three shifts; uncovered shifts will be reported."
    return ""


def rotation_count_preview(counts: tuple[int, int, int], weeks: int = 3) -> list[tuple[int, int, int]]:
    """Weekly head-counts if the base week is rotated strictly S1->S2->S3 (shows 4/3/3 -> 3/4/3 -> 3/3/4)."""
    out = [counts]
    for _ in range(weeks - 1):
        c = out[-1]
        out.append((c[2], c[0], c[1]))
    return out


def count_employees(groups: tuple[Group, ...]) -> int:
    return sum(len(g.employees) for g in groups)


def group_has_restrictions(group: Group) -> bool:
    return any(isinstance(e, Employee) and e.has_restrictions for e in group.employees)
