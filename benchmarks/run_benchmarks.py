"""Scale benchmark: import -> generate -> validate (inside generate) -> export, per headcount.

Usage: python benchmarks/run_benchmarks.py [100 1000 5000 10000]
Writes docs/BENCHMARKS.md. Synthetic data only; workbooks go to a temp dir.
"""
from __future__ import annotations

import os
import platform
import sys
import tempfile
import threading
import time
from pathlib import Path

import psutil
from openpyxl import Workbook

import shiftsync
from shiftsync.domain.policies import FridayMode, SchedulingPolicy, WeekendPolicy
from shiftsync.excel.reader import import_workbook
from shiftsync.services import insights, ops
from shiftsync.services.export import export_roster
from shiftsync.services.generate import GenerateRequest, generate_roster

ROOT = Path(__file__).resolve().parent.parent
TARGET_N, TARGET_S = 1000, 5.0


def make_input(path: Path, n: int, team_size: int = 25) -> None:
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Employees")
    ws.append(["Employee ID", "Employee Name", "Team", "Location", "Active"])
    for i in range(n):
        t = i // team_size
        ws.append([f"E{i:06d}", f"Person {i}", f"Team{t:04d}", f"Loc{t % 7}", "Yes"])
    wb.save(path)


class PeakRss:
    def __init__(self) -> None:
        self.p = psutil.Process()
        self.peak = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.peak = max(self.peak, self.p.memory_info().rss)
            time.sleep(0.05)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        self._t.join()
        self.peak = max(self.peak, self.p.memory_info().rss)


def run(n: int, tmp: Path) -> dict:
    src = tmp / f"in_{n}.xlsx"
    make_input(src, n)
    pol = SchedulingPolicy(weekend_policy=WeekendPolicy.STRICT_CALENDAR, friday_mode=FridayMode.ALTERNATE)
    with PeakRss() as mem:
        t0 = time.perf_counter()
        imp = import_workbook(src)
        t1 = time.perf_counter()
        res = generate_roster(GenerateRequest(imp.employees, 2026, 12, pol, imp.coverage, imp.history, src.name))
        t2 = time.perf_counter()
        insights.kpis(res.roster, res.report)  # dashboard: KPIs + drill-down rows
        insights.heatmap(res.roster, "week")
        insights.fairness(res.roster)
        ta = time.perf_counter()
        first = res.roster.employees[0]
        from datetime import date as _d
        ops.apply_leave(res.roster, [first.employee_id], [_d(2026, 12, 9)])  # one in-place edit incl. validation
        tl = time.perf_counter()
        from dataclasses import replace as _rp
        emps = [_rp(e, leave_dates=frozenset({_d(2026, 12, 9)})) if e.employee_id == first.employee_id else e
                for e in imp.employees]
        ops.regenerate_affected(res.roster, emps, GenerateRequest(imp.employees, 2026, 12, pol, imp.coverage, imp.history,
                                                                  src.name), [first.employee_id])  # one team only
        ti = time.perf_counter()
        t2b = time.perf_counter()
        out = export_roster(res.roster, res.report, tmp / f"out_{n}.xlsx", source_path=src,
                            source_sha256=imp.sha256, allow_overwrite=True, soft_gap_ack=True)
        t3 = time.perf_counter()
    gen_end = t2
    return dict(ana=ta - gen_end, leave=tl - ta, incr=ti - tl,n=n, status=str(res.status), strategy=res.roster.solver.strategy, hard=res.report.summary(),
                imp=t1 - t1 + (t1 - t0), gen=t2 - t1, exp=t3 - t2b, total=(t3 - t0) - (t2b - t2),
                rss=mem.peak / 2**20, size=os.path.getsize(out) / 2**20, timings=dict(res.timings))


def main() -> None:
    sizes = [int(a) for a in sys.argv[1:]] or [100, 1000, 5000, 10000]
    rows = []
    with tempfile.TemporaryDirectory() as d:
        for n in sizes:
            r = run(n, Path(d))
            rows.append(r)
            print(f"{n:>6}: import {r['imp']:.2f}s generate+validate {r['gen']:.2f}s export {r['exp']:.2f}s "
                  f"total {r['total']:.2f}s peak {r['rss']:.0f} MiB [{r['status']}/{r['strategy']}]", flush=True)
    import openpyxl
    import ortools
    import PySide6
    lines = ["# ShiftSync benchmarks", "",
             f"Measured by `python benchmarks/run_benchmarks.py` on {time.strftime('%Y-%m-%d')}.", "",
             f"- Hardware: {psutil.cpu_count(logical=True)} logical cores, {psutil.virtual_memory().total / 2**30:.0f} GiB RAM, {platform.platform()}",
             f"- Python {platform.python_version()}, ShiftSync {shiftsync.__version__}, OR-Tools {ortools.__version__}, "
             f"openpyxl {openpyxl.__version__}, PySide6 {PySide6.__version__}",
             "- Data: synthetic, teams of 25, STRICT_CALENDAR + Friday ALTERNATE, December 2026, AUTO strategy, no history.",
             "- Peak RSS is the whole process, sampled every 50 ms.", "",
             "Total = import + generate + export (the analytics and edit timings are interactive operations measured separately).",
             "", "| Employees | Strategy | Import s | Generate+validate s | Dashboard analytics s | One-person leave edit s | Incremental team regenerate s | Export s | Total s | Peak RSS MiB | Output MiB | Result |",
             "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for r in rows:
        lines.append(f"| {r['n']} | {r['strategy']} | {r['imp']:.2f} | {r['gen']:.2f} | {r['ana']:.2f} | {r['leave']:.2f} | {r['incr']:.2f} | {r['exp']:.2f} | {r['total']:.2f} | "
                     f"{r['rss']:.0f} | {r['size']:.1f} | {r['status']}; {r['hard']} |")
    t = next((r for r in rows if r["n"] == TARGET_N), None)
    lines += ["", "## Target check", ""]
    if t:
        ok = t["total"] <= TARGET_S
        lines.append(f"Target: {TARGET_N} employees import-to-export in under {TARGET_S:.0f} s. "
                     f"Measured {t['total']:.2f} s: **{'MET' if ok else 'MISSED'}**.")
    lines += ["", "Round robin is used for simple pools (pure arithmetic + independent validation). "
              "Pools needing constraints (leave, fixed shifts, coverage limits, strict-cycle conflicts) use CP-SAT, "
              "which is slower and bounded by the time limit; those cases are not covered by this table.", ""]
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "docs" / "BENCHMARKS.md").write_text("\n".join(lines), encoding="utf-8")
    print("wrote docs/BENCHMARKS.md")


if __name__ == "__main__":
    main()
