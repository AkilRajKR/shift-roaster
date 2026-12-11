"""`ShiftFlow --self-test`: prove an installed or packaged copy works, without opening a window.

It writes the sample template to a temporary folder, imports it, generates a month with the deterministic
rotation, generates it again with one person on leave (which needs the CP-SAT solver, so OR-Tools must be
packaged), checks both rosters with the independent validator and exports the complete workbook. No network
is used. Exit code 0 means every step passed. A windowed Windows build has no console to print to, so the
result is then also written to ShiftFlow_self_test.txt in the user's home folder.
"""
from __future__ import annotations

import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from .. import APP_NAME, __version__
from ..excel.reader import default_options, import_workbook, inspect_workbook
from ..excel.template import write_template
from .export import export_monthly
from .generate import generate_roster
from .history_store import HistoryStore
from .session import Session

YEAR, MONTH = 2026, 12


def run(echo=None) -> int:
    failures: list[str] = []
    lines: list[str] = []
    console = sys.stdout is not None

    def say(text: str) -> None:
        lines.append(text)
        if echo is not None:
            echo(text)
        elif console:
            print(text)

    def step(name: str, ok: bool, detail: str = "") -> None:
        say(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))
        if not ok:
            failures.append(name)

    say(f"{APP_NAME} {__version__} self-test")
    with tempfile.TemporaryDirectory(prefix="shiftflow_selftest_") as tmp:
        root = Path(tmp)
        try:
            src = write_template(root / "template.xlsx")
            insp = inspect_workbook(src)
            opts = default_options(insp)
            imp = import_workbook(src, opts)
            step("Read the sample workbook", imp.can_schedule and bool(imp.employees), f"{len(imp.employees)} employees")

            s = Session(store=HistoryStore(root / "history"))
            s.load_import(src, insp, opts, imp)
            s.set_month(YEAR, MONTH)
            t = time.perf_counter()
            res = generate_roster(s.build_request())
            step("Generate with the rotation", res.ok, f"{res.status}, {time.perf_counter() - t:.2f} s")

            assert s.imported is not None
            first = s.imported.employees[0]
            leave = {d for d in (res.roster.dates if res.roster else []) if d.weekday() < 5}
            s.imported.employees[0] = replace(first, leave_dates=frozenset(sorted(leave)[:2]))
            t = time.perf_counter()
            res2 = generate_roster(s.build_request())
            solver = res2.report is not None and res2.roster is not None and res2.roster.solver.strategy == "CP_SAT"
            step("Generate with leave (constraint solver)", res2.ok and solver,
                 f"{res2.status}, {time.perf_counter() - t:.2f} s")

            if res2.roster is not None and res2.report is not None:
                lv = sum(1 for c in res2.roster.codes[first.employee_id] if c == "LV")
                step("Leave appears in the roster", lv == 2, f"{lv} leave day(s)")
                step("Independent validation", res2.report.ok, f"{len(res2.report.errors)} hard-rule violation(s)")
                out = export_monthly("complete", res2.roster, res2.report, root / "selftest.xlsx", soft_gap_ack=True)
                step("Export the complete workbook", out.exists() and out.stat().st_size > 0, f"{out.stat().st_size:,} bytes")
        except Exception as exc:  # report, never crash: this is what a person runs to check an install
            step("Unexpected error", False, f"{type(exc).__name__}: {exc}")
    say("Self-test passed." if not failures else f"Self-test FAILED: {', '.join(failures)}")
    if echo is None and not console:
        (Path.home() / "ShiftFlow_self_test.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if not failures else 1
