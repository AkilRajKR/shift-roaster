"""Whitelist-based JSON encoding of the domain objects that make up a saved roster (no pickle, no code execution).

Every value is turned into plain JSON. Classes are tagged with ``"$"`` and only the registered ones can be decoded,
so a hand-edited or foreign file can never instantiate anything else.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from datetime import date, datetime, time
from enum import Enum
from typing import Any

from ..domain.employee import Employee
from ..domain.policies import (
    AnchorStrategy,
    CoverageRule,
    CoverageTable,
    FridayMode,
    HistoryRecord,
    PoolBy,
    RotationHistory,
    RotationMode,
    SchedulingPolicy,
    Strategy,
    WeekendPolicy,
)
from ..domain.roster import Override, Roster, SolverInfo, build_groups, freeze_mapping
from ..domain.shift import Shift
from ..scheduling.calendar_utils import month_info

_DATACLASSES: dict[str, type] = {c.__name__: c for c in (
    Employee, SchedulingPolicy, CoverageRule, CoverageTable, HistoryRecord, RotationHistory, SolverInfo, Override)}
_ENUMS: dict[str, type[Enum]] = {c.__name__: c for c in (
    Shift, WeekendPolicy, FridayMode, RotationMode, AnchorStrategy, PoolBy, Strategy)}


class SerializeError(ValueError):
    """The stored data is not something this version can read."""


def encode(v: Any) -> Any:
    if isinstance(v, Enum):  # before str: Shift and the policy enums are str subclasses
        return {"$e": type(v).__name__, "v": v.value}
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, datetime):  # before date: datetime is a date subclass
        return {"$dt": v.isoformat()}
    if isinstance(v, date):
        return {"$d": v.isoformat()}
    if isinstance(v, time):
        return {"$t": v.isoformat()}
    if isinstance(v, (set, frozenset)):
        return {"$set": sorted((encode(x) for x in v), key=repr)}
    if isinstance(v, tuple):
        return {"$tuple": [encode(x) for x in v]}
    if isinstance(v, list):
        return [encode(x) for x in v]
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        name = type(v).__name__
        if name not in _DATACLASSES:
            raise SerializeError(f"cannot store {name}")
        return {"$": name, **{f.name: encode(getattr(v, f.name)) for f in dataclasses.fields(v)}}
    if isinstance(v, Mapping):
        return {"$map": [[encode(k), encode(x)] for k, x in v.items()]}
    raise SerializeError(f"cannot store {type(v).__name__}")


def decode(v: Any) -> Any:
    if isinstance(v, list):
        return [decode(x) for x in v]
    if not isinstance(v, dict):
        return v
    try:
        if "$e" in v:
            return _ENUMS[v["$e"]](v["v"])
        if "$dt" in v:
            return datetime.fromisoformat(v["$dt"])
        if "$d" in v:
            return date.fromisoformat(v["$d"])
        if "$t" in v:
            return time.fromisoformat(v["$t"])
        if "$set" in v:
            return frozenset(decode(x) for x in v["$set"])
        if "$tuple" in v:
            return tuple(decode(x) for x in v["$tuple"])
        if "$map" in v:
            return {decode(k): decode(x) for k, x in v["$map"]}
        if "$" in v:
            cls = _DATACLASSES[v["$"]]
            names = {f.name for f in dataclasses.fields(cls)}
            return cls(**{k: decode(x) for k, x in v.items() if k in names})
    except (KeyError, ValueError, TypeError) as exc:
        raise SerializeError(f"unreadable stored value: {exc}") from exc
    raise SerializeError("unknown stored structure")


def roster_to_json(r: Roster) -> dict:
    return {
        "year": r.info.year, "month": r.info.month,
        "employees": encode(list(r.employees)),
        "codes": {k: list(v) for k, v in r.codes.items()},
        "week_shifts": encode({k: dict(v) for k, v in r.week_shifts.items()}),
        "policy": encode(r.policy), "coverage": encode(r.coverage), "history": encode(r.history),
        "solver": encode(r.solver), "generated_at": r.generated_at.isoformat(), "fingerprint": r.fingerprint,
        "rules_version": r.rules_version, "phases": dict(r.phases), "overrides": encode(list(r.overrides)),
        "warnings": list(r.warnings), "source_name": r.source_name,
    }


def roster_from_json(d: dict) -> Roster:
    try:
        policy = decode(d["policy"])
        emps = tuple(decode(d["employees"]))
        if not isinstance(policy, SchedulingPolicy) or not all(isinstance(e, Employee) for e in emps):
            raise SerializeError("unexpected stored content")
        return Roster(
            info=month_info(int(d["year"]), int(d["month"])), employees=emps,
            codes=freeze_mapping({k: tuple(v) for k, v in d["codes"].items()}),
            week_shifts=freeze_mapping({k: freeze_mapping(v) for k, v in decode(d["week_shifts"]).items()}),
            policy=policy, coverage=decode(d["coverage"]), history=decode(d["history"]),
            groups=build_groups(emps, policy.pool_by), solver=decode(d["solver"]),
            generated_at=datetime.fromisoformat(d["generated_at"]), fingerprint=d["fingerprint"],
            rules_version=d["rules_version"], phases=freeze_mapping(d.get("phases", {})),
            overrides=tuple(decode(d["overrides"])), warnings=tuple(d.get("warnings", ())),
            source_name=d.get("source_name", ""))
    except KeyError as exc:
        raise SerializeError(f"missing field {exc}") from exc
