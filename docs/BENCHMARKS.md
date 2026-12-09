# ShiftSync benchmarks

Measured by `python benchmarks/run_benchmarks.py` on 2026-12-09.

- Hardware: 4 logical cores, 16 GiB RAM, Linux-6.18.44-fc-v1422-x86_64-with-glibc2.39
- Python 3.13.18, ShiftSync 3.0.0, OR-Tools 9.15.6755, openpyxl 3.1.5, PySide6 6.12.1
- Data: synthetic, teams of 25, STRICT_CALENDAR + Friday ALTERNATE, December 2026, AUTO strategy, no history.
- Peak RSS is the whole process, sampled every 50 ms.

Total = import + generate + export (the analytics and edit timings are interactive operations measured separately).

| Employees | Strategy | Import s | Generate+validate s | Dashboard analytics s | One-person leave edit s | Incremental team regenerate s | Export s | Total s | Peak RSS MiB | Output MiB | Result |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| 100 | ROUND_ROBIN | 0.03 | 0.01 | 0.01 | 0.01 | 8.34 | 0.73 | 0.77 | 117 | 0.2 | OK; 0 hard error(s), 0 warning(s), 56 soft target gap row(s) |
| 1000 | ROUND_ROBIN | 0.27 | 0.15 | 0.11 | 0.12 | 8.54 | 6.05 | 6.47 | 121 | 1.9 | OK; 0 hard error(s), 0 warning(s), 560 soft target gap row(s) |
| 5000 | ROUND_ROBIN | 1.33 | 0.65 | 0.49 | 0.54 | 11.21 | 32.27 | 34.25 | 137 | 9.6 | OK; 0 hard error(s), 0 warning(s), 2800 soft target gap row(s) |
| 10000 | ROUND_ROBIN | 2.82 | 1.28 | 0.88 | 1.02 | 19.65 | 64.13 | 68.23 | 160 | 19.2 | OK; 0 hard error(s), 0 warning(s), 5600 soft target gap row(s) |

## Target check

Target: 1000 employees import-to-export in under 5 s. Measured 6.47 s: **MISSED**.

Round robin is used for simple pools (pure arithmetic + independent validation). Pools needing constraints (leave, fixed shifts, coverage limits, strict-cycle conflicts) use CP-SAT, which is slower and bounded by the time limit; those cases are not covered by this table.
