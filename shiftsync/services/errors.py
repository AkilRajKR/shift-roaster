"""Plain-language error messages for business users, plus a local technical log that never contains employee data.

The log records only the exception type and the code locations of the traceback (file, line, function): exception
*messages* are left out on purpose because they can quote cell values such as names or IDs."""

from __future__ import annotations

import traceback
from datetime import datetime
from pathlib import Path
from zipfile import BadZipFile

LOG_PATH = Path.home() / ".shiftsync" / "diagnostics.log"


def log_exception(exc: BaseException, path: Path | None = None) -> Path | None:
    p = path or LOG_PATH
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        frames = "".join(f"    {Path(f.filename).name}:{f.lineno} in {f.name}\n" for f in traceback.extract_tb(exc.__traceback__)[-8:])
        with p.open("a", encoding="utf-8") as fh:
            fh.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {type(exc).__name__}\n{frames}")
        return p
    except OSError:
        return None


def friendly(exc: BaseException) -> str:
    """What a manager should read instead of 'KeyError: Employee_ID'."""
    from ..services.export import ExportRefused
    if isinstance(exc, KeyError):
        col = str(exc.args[0]) if exc.args else "a required"
        return (f"The uploaded Excel file is missing the {col.replace('_', ' ')} column. Please add it, or rename the "
                "column header to match, and choose the workbook again.")
    if isinstance(exc, PermissionError):
        return ("ShiftFlow is not allowed to use that file or folder. Close the file if it is open in Excel, or choose "
                "a different folder, and try again.")
    if isinstance(exc, FileNotFoundError):
        return "That file or folder could not be found. It may have been moved or deleted. Please choose it again."
    if isinstance(exc, FileExistsError):
        return "A file with that name already exists. Choose another name or confirm that it may be replaced."
    if isinstance(exc, BadZipFile) or type(exc).__name__ == "InvalidFileException":
        return "This is not a valid Excel (.xlsx) workbook. Open it in Excel, save it as .xlsx, and choose it again."
    if isinstance(exc, ExportRefused):
        return str(exc)
    if isinstance(exc, MemoryError):
        return "The workbook is too large for the memory available. Split it by team and try again."
    if isinstance(exc, OSError):
        return "The file could not be read or written (disk full, network drive unavailable or file locked)."
    if isinstance(exc, ValueError) and str(exc):
        return str(exc)
    return ("Something unexpected happened. Nothing was changed and your data is safe. "
            "A technical note (without employee data) was saved to the diagnostic log.")
