"""Run every scenario workbook through the real ShiftFlow engine and record what actually happened.

    python samples/scenarios/measure.py        # builds the workbooks, runs them, writes outcomes.json

Nothing here predicts an outcome: each number in outcomes.json is read from the engine's own result
(import report, generation, independent validator, KPIs, roster grid).
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

import scenarios as sc  # noqa: E402

from shiftsync.excel.reader import default_options, import_workbook, inspect_workbook  # noqa: E402
from shiftsync.excel.safety import UnsafeWorkbookError  # noqa: E402
from shiftsync.services import insights  # noqa: E402
from shiftsync_web import pipeline  # noqa: E402


def lift_web_caps() -> None:
    """This script is not a web request: lift the web edition's size caps (the 1,000-person file needs it)."""
    pipeline.MAX_EMPLOYEES = 100_000
    pipeline.MAX_UPLOAD_BYTES = 200_000_000

MON = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def build_roundtrip(path: Path) -> None:
    """Scenario 30: a real December export of a 40-person, 4-team roster becomes the January input."""
    from shiftsync.services.export import export_monthly

    emp = (sc.crew("A", "Alpha", 12) + sc.crew("B", "Bravo", 10) + sc.crew("C", "Charlie", 10) + sc.crew("D", "Delta", 8))
    emp[2][10] = "2026-12-08..2026-12-10"
    src = path.parent / "_roundtrip_source.xlsx"
    sc.write(src, emp)
    run = pipeline.run(src.read_bytes(), src.name, 2026, 12)
    s = run.session
    assert s.result is not None
    export_monthly("roster", s.result.roster, s.result.report, path, memo=s._memo, source_sha256=None,
                   allow_overwrite=True, soft_gap_ack=True)
    src.unlink()


def _kpi(d: dict[str, Any], key: str) -> Any:
    for k in d["kpis"]:
        if k["key"] == key:
            return k["value"]
    return None


def _split(d: dict[str, Any]) -> list[dict[str, Any]]:
    """People per shift for each team on the first two Mondays that fall in the month."""
    dates = d["roster"]["dates"]
    mondays = [i for i, iso in enumerate(dates) if date.fromisoformat(iso).weekday() == 0][:3]
    out = []
    teams = sorted({r["team"] for r in d["roster"]["rows"]})
    for team in teams:
        rows = [r for r in d["roster"]["rows"] if r["team"] == team]
        weeks = []
        for i in mondays:
            c = Counter(r["codes"][i] for r in rows)
            weeks.append({"monday": dates[i], "S1": c.get("S1", 0), "S2": c.get("S2", 0), "S3": c.get("S3", 0),
                          "LV": c.get("LV", 0), "NA": c.get("NA", 0)})
        out.append({"team": team, "people": len(rows), "weeks": weeks})
    return out


SUCC = {"S1": "S2", "S2": "S3", "S3": "S1"}


def _continuity(path: Path, d: dict[str, Any]) -> dict[str, Any] | None:
    """Does each person's first shift of the month follow from the shift in the Rotation History sheet?"""
    import openpyxl

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    if "Rotation History" not in wb.sheetnames:
        return None
    rows = list(wb["Rotation History"].iter_rows(values_only=True))
    head = [str(h) for h in rows[0]]
    hist = {}
    for r in rows[1:]:
        if r[0]:
            hist[str(r[0])] = (r[head.index("Week Start")], r[head.index("Shift")])
    first = date.fromisoformat(d["roster"]["dates"][0])
    mon = first.fromordinal(first.toordinal() - first.weekday())
    checked, matched, sample = 0, 0, []
    for row in d["roster"]["rows"]:
        if row["id"] not in hist:
            continue
        wk, last = hist[row["id"]]
        wk = wk.date() if hasattr(wk, "date") else wk
        steps = (mon - wk).days // 7
        want = last
        for _ in range(steps % 3):
            want = SUCC[want]
        got = next((c for c in row["codes"] if c in ("S1", "S2", "S3")), "")
        checked += 1
        matched += got == want
        if len(sample) < 4:
            sample.append({"id": row["id"], "last_shift": last, "weeks_later": steps, "first_shift": got})
    return {"checked": checked, "followed_rotation": matched, "sample": sample}


def run_one(path: Path, year: int, month: int) -> dict[str, Any]:
    out: dict[str, Any] = {"month": f"{MON[month]} {year}"}
    t0 = time.perf_counter()
    # 1. the workbook exactly as uploaded
    try:
        insp = inspect_workbook(path)
        imp = import_workbook(path, default_options(insp))
        summ = insights.import_summary(imp)
        out["upload"] = {"records": summ.total_records, "valid": summ.valid, "invalid": summ.invalid,
                         "duplicates": summ.duplicates, "locations": summ.locations, "teams": summ.teams,
                         "restricted": summ.restricted, "schedulable_as_is": bool(imp.can_schedule),
                         "repairable": bool(imp.errors and imp.fixable),
                         "problems": [f"{r['sheet']} row {r['row']} {r['column']}: {r['reason']}"
                                      for r in insights.validation_rows(imp) if r["severity"] == "ERROR"][:6]}
    except UnsafeWorkbookError as exc:
        out["upload"] = {"refused": str(exc)}
    except Exception as exc:  # the same plain-language path the app uses
        from shiftsync.services.errors import friendly
        out["upload"] = {"refused": friendly(exc)}
    # 2. the full pipeline (repair, generate, validate)
    try:
        run = pipeline.run(path.read_bytes(), path.name, year, month)
    except pipeline.WebError as exc:
        out["result"] = {"generated": False, "message": str(exc), "details": exc.details[:6]}
        out["seconds"] = round(time.perf_counter() - t0, 2)
        return out
    d = pipeline.summary(run)
    v = d["validation"]
    out["result"] = {
        "generated": True,
        "engine": d["engine"]["strategy"], "engine_status": d["engine"]["status"], "engine_seconds": d["engine"]["seconds"],
        "scheduled": d["import"]["scheduled"], "repair": {k: d["import"][k] for k in ("merged", "renumbered", "set_aside")},
        "fixes": d["import"]["fixes"][:4],
        "hard_errors": v["hard_errors"], "error_codes": sorted({e["code"] for e in v["errors"]}),
        "warning_codes": dict(Counter(w["code"] for w in v["warning_list"])), "checks_run": v["checks_run"],
        "understaffed": _kpi(d, "under"), "overstaffed": _kpi(d, "over"), "unassigned": _kpi(d, "unassigned"),
        "on_leave": _kpi(d, "leave"), "coverage": _kpi(d, "coverage"), "planned_hours": _kpi(d, "hours"),
        "verdict": d["visual"]["verdict"], "split": _split(d),
        "working_days": next((t["value"] for t in d["visual"]["tiles"] if t["label"] == "Working days"), None),
    }
    out["result"]["continuity"] = _continuity(path, d)
    emps = run.session.imported.employees if run.session.imported else []
    if path.name.startswith("18_"):
        out["result"]["phones"] = {e.employee_id: e.phone for e in emps}
    out["seconds"] = round(time.perf_counter() - t0, 2)
    return out


def measure() -> dict[str, Any]:
    lift_web_caps()
    sc.build_all(HERE)
    rt = HERE / "30_Previous_Month_Roster_As_Next_Month_Input.xlsx"
    build_roundtrip(rt)
    result: dict[str, Any] = {}
    for s in sc.SCENARIOS:
        path = HERE / s.filename
        result[s.key] = [run_one(path, y, m) for y, m in s.months]
        r = result[s.key][0]["result"]
        print(f"{s.key:55s} {'ok ' if r['generated'] else 'REFUSED'} {result[s.key][0]['seconds']:6.2f}s")
    (HERE / "outcomes.json").write_text(json.dumps(result, indent=1, default=str))
    return result


if __name__ == "__main__":
    measure()
    print("wrote", HERE / "outcomes.json", date.today())
