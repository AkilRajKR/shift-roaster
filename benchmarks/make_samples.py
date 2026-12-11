"""Generate the sample workbooks in ./samples (template, input, Dec-2026 output, Jan-2027 continuation)."""
from __future__ import annotations

from pathlib import Path

from shiftsync.domain.policies import FridayMode, SchedulingPolicy, WeekendPolicy
from shiftsync.excel.reader import import_workbook
from shiftsync.excel.template import write_template
from shiftsync.services.export import export_monthly, export_roster
from shiftsync.services.generate import GenerateRequest, generate_roster

OUT = Path(__file__).resolve().parent.parent / "samples"


def main() -> None:
    OUT.mkdir(exist_ok=True)
    write_template(OUT / "ShiftSync_Template_Blank.xlsx", sample=False)
    src = write_template(OUT / "ShiftSync_Sample_Input.xlsx", sample=True)
    imp = import_workbook(src)
    pol = SchedulingPolicy(weekend_policy=WeekendPolicy.STRICT_CALENDAR, friday_mode=FridayMode.ALTERNATE)
    r1 = generate_roster(GenerateRequest(imp.employees, 2026, 12, pol, imp.coverage, imp.history, src.name))
    dec = export_roster(r1.roster, r1.report, OUT / "ShiftSync_Roster_2026-12.xlsx", source_path=src,
                        source_sha256=imp.sha256, allow_overwrite=True, soft_gap_ack=True)
    imp2 = import_workbook(dec)
    r2 = generate_roster(GenerateRequest(imp2.employees, 2027, 1, pol, imp2.coverage, imp2.history, dec.name))
    export_roster(r2.roster, r2.report, OUT / "ShiftSync_Roster_2027-01_continuation.xlsx", source_path=dec,
                  source_sha256=imp2.sha256, allow_overwrite=True, soft_gap_ack=True)
    # v3.1: the monthly report workbooks (January compares with December)
    export_monthly("complete", r1.roster, r1.report, OUT / "ShiftSync_Roster_and_Report_2026_12.xlsx", source_path=src,
                   allow_overwrite=True, soft_gap_ack=True)
    export_monthly("report", r2.roster, r2.report, OUT / "ShiftSync_Report_2027_01_with_comparison.xlsx", prev=r1.roster,
                   source_path=dec, allow_overwrite=True)
    print("Dec:", r1.status, r1.report.summary(), "| Jan:", r2.status, r2.report.summary())


if __name__ == "__main__":
    main()
