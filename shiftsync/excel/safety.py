"""Treat every workbook as untrusted: bounded ZIP checks, macro/external-link rejection, safe export strings."""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path


class UnsafeWorkbookError(Exception):
    """Raised when a workbook must not be opened (message is safe to show to the user)."""


@dataclass(frozen=True)
class Limits:
    max_compressed_bytes: int = 50 * 1024 * 1024
    max_uncompressed_bytes: int = 400 * 1024 * 1024
    max_entry_bytes: int = 200 * 1024 * 1024
    max_ratio: int = 150
    max_entries: int = 2_000
    max_sheets: int = 60
    max_rows: int = 200_000
    max_cols: int = 200


DEFAULT_LIMITS = Limits()
_DANGEROUS_PARTS = ("vbaproject", "externallinks/", "embeddings/", "activex", "oleobject")
_XML_SNIFF = 4096


def check_workbook_file(path: str | Path, limits: Limits = DEFAULT_LIMITS) -> None:
    p = Path(path)
    if not p.is_file():
        raise UnsafeWorkbookError(f"File not found: {p.name}")
    if p.suffix.lower() != ".xlsx":
        raise UnsafeWorkbookError("Only .xlsx workbooks are supported (not .xls, .xlsm, .xlsb or .csv).")
    size = p.stat().st_size
    if size == 0:
        raise UnsafeWorkbookError("The file is empty.")
    if size > limits.max_compressed_bytes:
        raise UnsafeWorkbookError(f"File is larger than the {limits.max_compressed_bytes // 2**20} MB limit.")
    with open(p, "rb") as fh:
        head = fh.read(8)
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        raise UnsafeWorkbookError("This looks like an encrypted or legacy Office file; save it as a plain .xlsx.")
    if not zipfile.is_zipfile(p):
        raise UnsafeWorkbookError("The file is not a valid .xlsx (ZIP) workbook.")
    try:
        with zipfile.ZipFile(p) as z:
            infos = z.infolist()
            if len(infos) > limits.max_entries:
                raise UnsafeWorkbookError("The workbook contains too many internal parts.")
            total = 0
            names = []
            for zi in infos:
                n = zi.filename.replace("\\", "/")
                names.append(n.lower())
                if n.startswith("/") or ".." in n.split("/"):
                    raise UnsafeWorkbookError("The workbook contains unsafe internal paths.")
                if zi.file_size > limits.max_entry_bytes:
                    raise UnsafeWorkbookError("A part of the workbook expands beyond the allowed size.")
                if zi.compress_size and zi.file_size / max(1, zi.compress_size) > limits.max_ratio and zi.file_size > 1_000_000:
                    raise UnsafeWorkbookError("Suspicious compression ratio (possible ZIP bomb).")
                total += zi.file_size
                if total > limits.max_uncompressed_bytes:
                    raise UnsafeWorkbookError("The workbook expands beyond the allowed uncompressed size.")
            if "[content_types].xml" not in names or "xl/workbook.xml" not in names:
                raise UnsafeWorkbookError("This is not an Excel workbook (missing workbook parts).")
            for n in names:
                if any(part in n for part in _DANGEROUS_PARTS):
                    raise UnsafeWorkbookError(
                        "The workbook contains macros, external links or embedded objects, which are rejected for safety."
                    )
            ct = z.read("[Content_Types].xml").lower()
            if b"macroenabled" in ct or b"vbaproject" in ct:
                raise UnsafeWorkbookError("Macro-enabled workbooks are rejected for safety.")
            for zi in infos:
                if zi.filename.lower().endswith((".xml", ".rels")):
                    with z.open(zi) as fh:
                        chunk = fh.read(_XML_SNIFF).lower()
                    if b"<!doctype" in chunk or b"<!entity" in chunk:
                        raise UnsafeWorkbookError("The workbook XML contains entity declarations and was rejected.")
    except zipfile.BadZipFile as exc:
        raise UnsafeWorkbookError("The workbook is corrupt (bad ZIP structure).") from exc


# ------------------------------------------------------------------ exports
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def looks_like_formula(text: object) -> bool:
    return isinstance(text, str) and text.lstrip().startswith(_FORMULA_START)


def safe_text(value: object) -> object:
    """Return value unchanged unless it is a string that Excel could treat as a formula.

    Dangerous strings are prefixed with an apostrophe-equivalent (a leading single quote is NOT used because it
    would show in the cell); instead the writer stores them as an explicit string cell AND we prepend a zero-width-free
    visible marker only when the text begins with '='/'+'/'@'. Here we use the OWASP convention: prefix with "'".
    """
    if isinstance(value, str) and value and value[0] in "=+-@\t\r":
        return "'" + value
    return value


_BAD_SHEET = re.compile(r"[\[\]\:\*\?\/\\]")


def safe_sheet_name(name: str, used: set[str]) -> str:
    base = _BAD_SHEET.sub("-", name).strip("' ")[:31] or "Sheet"
    cand, i = base, 2
    while cand.lower() in {u.lower() for u in used}:
        suffix = f" ({i})"
        cand = base[: 31 - len(suffix)] + suffix
        i += 1
    used.add(cand)
    return cand
