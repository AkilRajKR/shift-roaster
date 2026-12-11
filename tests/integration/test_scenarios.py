"""The 34 scenario workbooks in samples/scenarios must keep doing what docs/ShiftFlow_Scenario_Guide.pdf says."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "samples" / "scenarios"))

import measure  # noqa: E402
import scenarios as sc  # noqa: E402

from shiftsync_web import pipeline  # noqa: E402


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    """Build every workbook in a temp folder and run it once through the real engine (caps restored afterwards)."""
    mp = pytest.MonkeyPatch()
    mp.setattr(pipeline, "MAX_EMPLOYEES", 100_000)
    mp.setattr(pipeline, "MAX_UPLOAD_BYTES", 200_000_000)
    folder = tmp_path_factory.mktemp("scenarios")
    sc.build_all(folder)
    measure.build_roundtrip(folder / "30_Previous_Month_Roster_As_Next_Month_Input.xlsx")
    out = {}
    for s in sc.SCENARIOS:
        out[s.key.split("_")[0]] = [measure.run_one(folder / s.filename, y, m) for y, m in s.months]
    yield out
    mp.undo()


def r(results, n, i=0):
    return results[n][i]["result"]


def test_every_scenario_file_exists_and_is_documented(results):
    assert len(sc.SCENARIOS) >= 20
    assert (ROOT / "docs" / "ShiftFlow_Scenario_Guide.pdf").exists()
    for s in sc.SCENARIOS:
        assert (ROOT / "samples" / "scenarios" / s.filename).exists(), s.filename


def test_no_generated_roster_has_a_hard_violation(results):
    for n, runs in results.items():
        for run in runs:
            res = run["result"]
            if res["generated"]:
                assert res["hard_errors"] == 0, n


def test_even_rotation_split_for_team_sizes_3_15_20_5(results):
    split = {t["team"]: t for t in r(results, "01")["split"]}
    for w in split["Alpha"]["weeks"]:
        assert (w["S1"], w["S2"], w["S3"]) == (1, 1, 1)
    for w in split["Bravo"]["weeks"]:
        assert (w["S1"], w["S2"], w["S3"]) == (5, 5, 5)
    for team, total in (("Charlie", 20), ("Delta", 5)):
        for w in split[team]["weeks"]:
            counts = sorted((w["S1"], w["S2"], w["S3"]))
            assert sum(counts) == total and counts[-1] - counts[0] <= 1


def test_leave_and_unavailable_people(results):
    assert r(results, "03")["on_leave"] == "1" and r(results, "03")["understaffed"] == "0"
    assert r(results, "04")["on_leave"] == "4"  # Pending and Rejected availability rows are ignored
    assert r(results, "05")["unassigned"] == "4"
    assert r(results, "32")["on_leave"] == "4" and int(r(results, "32")["understaffed"]) > 0


def test_repairs_and_rows_set_aside(results):
    d = r(results, "16")
    assert (d["repair"]["merged"], d["repair"]["renumbered"], d["scheduled"]) == (2, 1, 9)
    assert (r(results, "17")["repair"]["set_aside"], r(results, "17")["scheduled"]) == (5, 10)
    assert (r(results, "08")["repair"]["set_aside"], r(results, "08")["scheduled"]) == (1, 8)
    assert (r(results, "28")["repair"]["set_aside"], r(results, "28")["scheduled"]) == (1, 5)


def test_refusals_explain_themselves(results):
    for n in ("11", "23", "29"):
        assert not r(results, n)["generated"]
    assert any("infeasible" in d for d in r(results, "11")["details"])
    assert any("MAX_WEEKLY_HOURS" in d for d in r(results, "23")["details"])
    assert "No employee list" in r(results, "29")["message"]


def test_coverage_targets(results):
    assert r(results, "09")["understaffed"] == "0"
    assert int(r(results, "10")["understaffed"]) > 0
    assert r(results, "13")["understaffed"] == "0"
    assert r(results, "26")["understaffed"] == "0" and r(results, "26")["scheduled"] == 100


def test_rotation_history_is_continued(results):
    for n, people in (("14", 9), ("30", 40)):
        c = r(results, n)["continuity"]
        assert c["checked"] == people and c["followed_rotation"] == people


def test_policy_settings_change_the_outcome(results):
    assert int(r(results, "19")["understaffed"]) > int(r(results, "20")["understaffed"])  # per-city pools are lumpier
    assert "FRIDAY_S2_CARRYOVER" not in r(results, "21")["warning_codes"]  # strict calendar, Friday ends 23:45
    assert r(results, "22")["understaffed"] == "4"  # Friday evening exempt: S2 short on four Fridays
    assert r(results, "24A")["understaffed"] == "0" and int(r(results, "24B")["understaffed"]) > 0

    def heavy(n):
        return [max(w, key=w.get) for w in ({k: x[k] for k in ("S1", "S2", "S3")} for x in r(results, n)["split"][0]["weeks"])]
    assert set(heavy("25A")) == {"S3"} and set(heavy("25B")) == {"S2"}


def test_phones_and_headers(results):
    ph = r(results, "18")["phones"]
    assert ph["Q002"] == "09876543210" and ph["Q001"] == "+91 98765 43210"
    assert r(results, "18")["unassigned"] == "1"


def test_month_edge_cases(results):
    assert [x["result"]["working_days"] for x in results["31"]] == ["21", "23", "21", "20", "21"]


@pytest.mark.slow
def test_large_file_scenario(results):
    d = r(results, "27")
    assert d["scheduled"] == 1000 and d["engine"] == "ROUND_ROBIN"
