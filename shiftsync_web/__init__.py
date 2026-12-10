"""ShiftFlow web edition: the same engine as the desktop app behind a small stateless HTTP interface.

It adds no scheduling rules. Every step (import, repair, generate, independent validation, report, export) is a call into
the ``shiftsync`` package; this package only turns a request into those calls and the results into JSON or a workbook.
Nothing is stored: the uploaded workbook lives in a temporary folder for the duration of one request.
"""

WEB_VERSION = "1.0.0"
