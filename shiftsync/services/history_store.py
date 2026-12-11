"""Local roster history: one JSON file per month in a private folder. No database, no network.

Layout (``$SHIFTSYNC_HOME`` or ``~/.shiftsync``)::

    history/2025-12.json            the saved roster of that month (assignments, overrides, rotation history)
    history/archive/2025-12_<ts>.json   earlier versions, kept when a month is saved again (newest 5 per month)

Writes are atomic (temp file + replace). A file that cannot be read is reported, never deleted or overwritten silently.
"""

from __future__ import annotations

import builtins
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .. import RULES_VERSION
from ..domain.roster import Roster
from ..scheduling.validator import ValidationReport, validate_roster
from .analytics import next_history
from .serialize import SerializeError, encode, roster_from_json, roster_to_json

FORMAT_VERSION = 1
KEEP_ARCHIVED = 5
_NAME = re.compile(r"^(\d{4})-(\d{2})\.json$")


def default_root() -> Path:
    home = os.environ.get("SHIFTSYNC_HOME")
    return (Path(home) if home else Path.home() / ".shiftsync") / "history"


def validation_status(report: ValidationReport) -> str:
    if report.errors:
        return "Hard-rule violations"
    if report.warnings or report.soft_gaps:
        return "Valid, with warnings"
    return "Valid"


@dataclass(frozen=True)
class SavedMeta:
    year: int
    month: int
    generated_at: str
    saved_at: str
    employee_count: int
    status: str
    source_name: str
    overrides: int
    fingerprint: str
    path: Path

    @property
    def key(self) -> tuple[int, int]:
        return (self.year, self.month)

    @property
    def label(self) -> str:
        return datetime(self.year, self.month, 1).strftime("%B %Y")


@dataclass(frozen=True)
class SavedRoster:
    meta: SavedMeta
    roster: Roster


class HistoryStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else default_root()
        self.problems: builtins.list[str] = []  # files that could not be read (name + reason), shown to the user
        self._meta_cache: dict[Path, tuple[int, int, SavedMeta]] = {}  # path -> (mtime_ns, size, meta)

    def _file(self, year: int, month: int) -> Path:
        return self.root / f"{year:04d}-{month:02d}.json"

    def exists(self, year: int, month: int) -> bool:
        return self._file(year, month).exists()

    def _meta_from(self, data: dict, path: Path) -> SavedMeta:
        m = data["meta"]
        return SavedMeta(int(m["year"]), int(m["month"]), m["generated_at"], m["saved_at"], int(m["employee_count"]),
                         m["status"], m.get("source_name", ""), int(m.get("overrides", 0)), m.get("fingerprint", ""), path)

    def list(self) -> builtins.list[SavedMeta]:
        """Saved months, newest first. Unreadable files are skipped and noted in ``problems``."""
        self.problems = []
        out: builtins.list[SavedMeta] = []
        if not self.root.is_dir():
            return out
        for p in self.root.iterdir():
            if not _NAME.match(p.name):
                continue
            try:
                st = p.stat()
                hit = self._meta_cache.get(p)
                if hit is not None and hit[:2] == (st.st_mtime_ns, st.st_size):
                    out.append(hit[2])  # unchanged since last time: do not parse the whole file again
                    continue
                meta = self._meta_from(json.loads(p.read_text(encoding="utf-8")), p)
                self._meta_cache[p] = (st.st_mtime_ns, st.st_size, meta)
                out.append(meta)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.problems.append(f"{p.name}: {exc.__class__.__name__}")
        return sorted(out, key=lambda m: m.key, reverse=True)

    def load(self, year: int, month: int) -> SavedRoster:
        p = self._file(year, month)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if int(data.get("format_version", 0)) > FORMAT_VERSION:
                raise SerializeError("saved by a newer version of ShiftFlow")
            return SavedRoster(self._meta_from(data, p), roster_from_json(data["roster"]))
        except FileNotFoundError as exc:
            raise SerializeError(f"No saved roster for {year}-{month:02d}.") from exc
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SerializeError(f"The saved roster for {year}-{month:02d} could not be read ({exc}).") from exc

    def load_validated(self, year: int, month: int) -> tuple[SavedRoster, ValidationReport]:
        """Load and re-run the independent validator, so a stored roster is never trusted blindly."""
        sr = self.load(year, month)
        return sr, validate_roster(sr.roster)

    def save(self, roster: Roster, report: ValidationReport, *, now: datetime | None = None) -> SavedMeta:
        """Write the month's record. An existing record is archived first, never lost."""
        now = now or datetime.now().astimezone()
        y, m = roster.info.year, roster.info.month
        meta = {
            "year": y, "month": m, "generated_at": roster.generated_at.isoformat(), "saved_at": now.isoformat(),
            "employee_count": len(roster.employees), "status": validation_status(report),
            "source_name": roster.source_name, "overrides": len(roster.overrides), "fingerprint": roster.fingerprint,
        }
        payload = {
            "format_version": FORMAT_VERSION, "app_rules_version": RULES_VERSION, "meta": meta,
            "roster": roster_to_json(roster),
            "next_rotation_history": encode(next_history(roster)),  # what the following month continues from
        }
        self.root.mkdir(parents=True, exist_ok=True)
        target = self._file(y, m)
        if target.exists():
            self._archive(target, y, m, now)
        fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".json", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return self._meta_from(payload, target)

    def _archive(self, target: Path, y: int, m: int, now: datetime) -> None:
        arch = self.root / "archive"
        arch.mkdir(parents=True, exist_ok=True)
        stamp = now.strftime("%Y%m%d_%H%M%S_%f")
        os.replace(target, arch / f"{y:04d}-{m:02d}_{stamp}.json")
        old = sorted(arch.glob(f"{y:04d}-{m:02d}_*.json"))
        for p in old[:-KEEP_ARCHIVED]:
            p.unlink(missing_ok=True)

    def archived(self, year: int, month: int) -> builtins.list[Path]:
        return sorted((self.root / "archive").glob(f"{year:04d}-{month:02d}_*.json")) if (self.root / "archive").is_dir() else []

    def previous(self, year: int, month: int):
        """Roster saved for the month before (year, month), or None."""
        y, m = (year - 1, 12) if month == 1 else (year, month - 1)
        if not self.exists(y, m):
            return None
        try:
            return self.load(y, m).roster
        except SerializeError:
            return None
