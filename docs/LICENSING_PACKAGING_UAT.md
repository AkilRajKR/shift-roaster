# Licensing, packaging, data protection, accessibility, UAT

## Third-party licences (verify against the exact wheels you ship)
| Package | Licence | Note |
|---|---|---|
| PySide6 / Shiboken6 | LGPL-3.0 (Qt for Python) | Dynamic linking (one-folder build) satisfies LGPL; ship licence text, allow library replacement. Commercial Qt licence is the alternative. |
| OR-Tools | Apache-2.0 | Keep NOTICE. |
| openpyxl / et-xmlfile | MIT | |
| defusedxml | PSF | |
| tzdata | Apache-2.0 | |
This is an engineering summary, not legal advice; have counsel confirm before commercial distribution.

## Packaging
`pip install -e ".[gui]" pyinstaller && pyinstaller packaging/shiftflow.spec --noconfirm` on the target OS, then `dist/ShiftFlow/ShiftFlow --self-test` (see docs/DEPLOYMENT.md).
The development environment is Linux; **no Windows build was produced or tested here.** Smoke-test on a clean
Windows VM: launch, download template, import, generate, export, open in Excel.
Offline install: `pip download -r requirements.lock -d wheels` on a connected machine, then
`pip install --no-index --find-links wheels -r requirements.lock` on the offline one.

## Data protection
No network calls, no telemetry, no database, no cache or temp files outside the chosen export path
(export writes a temp file beside the destination and renames it). Employee data lives in memory only until
you close the app. Sample data in `samples/` is synthetic. Exported files contain names: handle them per your policy.

## Accessibility
Shifts are shown with glyph + text code, never colour alone; light and dark themes; full keyboard navigation
via Qt defaults; tooltips on cells. Not yet audited with a screen reader.

## UAT checklist
1. Template downloads and re-imports with 0 errors.  2. Feb 2028 (29 days) and Feb 2027 (28 days) generate correct grids.
3. Weekend policy unset -> Generate disabled.  4. ROSTER_DATE without acknowledgement -> blocked.
5. Hard error present -> export disabled.  6. Export then re-import -> history carried, no double count.
7. Cancel during CP-SAT -> no partial roster.  8. Exporting onto the input file is refused.
