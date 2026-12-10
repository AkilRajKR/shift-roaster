"""Background workers. Heavy work runs off the GUI thread; results come back through signals only."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

from ...excel.reader import ImportOptions, ImportResult, WorkbookInspection, import_workbook, inspect_workbook
from ...excel.safety import UnsafeWorkbookError
from ...services.errors import friendly, log_exception
from ...services.export import export_roster
from ...services.generate import GenerateRequest, GenerationResult, generate_roster


class Worker(QObject):
    progress = Signal(str, float)  # stage text, fraction (negative = indeterminate)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def emit_progress(self, stage: str, frac: float | None) -> None:
        self.progress.emit(stage, -1.0 if frac is None else float(frac))

    def work(self):  # pragma: no cover - overridden
        raise NotImplementedError

    def run(self) -> None:
        try:
            result = self.work()
            if self.cancel_event.is_set():
                self.cancelled.emit()
            else:
                self.finished.emit(result)
        except UnsafeWorkbookError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:
            log_exception(exc)
            self.failed.emit(friendly(exc))


class ImportWorker(Worker):
    def __init__(self, path: str, options: ImportOptions | None = None, reuse: WorkbookInspection | None = None):
        super().__init__()
        self.path, self.options, self.reuse = path, options, reuse

    def work(self) -> tuple[WorkbookInspection, ImportOptions, ImportResult]:
        from ...excel.reader import default_options
        self.emit_progress("Checking workbook safety and structure", None)
        insp = self.reuse or inspect_workbook(self.path)
        opts = self.options or default_options(insp)
        if not opts.sheets:
            opts.sheets = list(insp.selected)
        self.emit_progress("Reading and validating rows", None)
        res = import_workbook(self.path, opts)
        return insp, opts, res


class GenerateWorker(Worker):
    def __init__(self, request: GenerateRequest):
        super().__init__()
        self.request = request

    def work(self) -> GenerationResult:
        return generate_roster(self.request, self.emit_progress, self.cancel_event)


class ExportWorker(Worker):
    def __init__(self, roster, report, dest: str, source_path, source_sha: str, allow_overwrite: bool,
                 soft_ack: bool, filter_note: str):
        super().__init__()
        self.args = (roster, report, dest)
        self.kw = dict(source_path=source_path, source_sha256=source_sha, allow_overwrite=allow_overwrite,
                       soft_gap_ack=soft_ack, filter_note=filter_note)

    def work(self) -> Path:
        self.emit_progress("Writing Excel workbook", None)
        out = export_roster(*self.args, **self.kw)
        self.emit_progress("Verified by re-opening the file", 1.0)
        return out


class CallWorker(Worker):
    """Runs any callable off the GUI thread (analytics, Smart Fix, what-if, filtered exports...)."""

    def __init__(self, fn, *args, **kw):
        super().__init__()
        self.fn, self.args, self.kw = fn, args, kw

    def work(self):
        return self.fn(*self.args, **self.kw)


class Job:
    """Owns a QThread + worker pair; keeps both alive until finished."""

    def __init__(self, worker: Worker, parent: QObject | None = None):
        self.worker = worker
        self.thread = QThread(parent)
        worker.moveToThread(self.thread)
        self.thread.started.connect(worker.run)
        for sig in (worker.finished, worker.failed, worker.cancelled):
            sig.connect(self.thread.quit)

    def start(self) -> None:
        self.thread.start()

    def cleanup(self) -> None:
        self.thread.quit()
        self.thread.wait(5000)
