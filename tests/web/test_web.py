"""Web edition: the Flask app must give the same answers as the desktop engine and fail politely."""

from __future__ import annotations

import io
import json
from pathlib import Path

import openpyxl
import pytest

from shiftsync_web import pipeline
from shiftsync_web.server import app

ROOT = Path(__file__).resolve().parents[2]
DUPES = ROOT / "tests" / "data" / "expanded_with_duplicates.xlsx"
SAMPLE = ROOT / "samples" / "ShiftSync_Sample_Input.xlsx"


@pytest.fixture()
def client():
    app.config["TESTING"] = True
    return app.test_client()


def _post(client, path: Path, **q):
    q.setdefault("year", 2026)
    q.setdefault("month", 12)
    return client.post("/api/generate", query_string=q, data=path.read_bytes(),
                       content_type="application/octet-stream")


def test_health_and_page(client):
    h = client.get("/api/health").get_json()
    assert h["ok"] and h["limits"]["max_employees"] > 0
    page = client.get("/")
    assert page.status_code == 200 and b"ShiftFlow" in page.data
    assert page.headers["Cache-Control"] == "no-store"


def test_template_is_a_real_workbook(client):
    r = client.get("/api/template")
    assert r.status_code == 200
    assert openpyxl.load_workbook(io.BytesIO(r.data)).sheetnames


def test_duplicates_are_repaired_and_roster_generated(client):
    r = _post(client, DUPES)
    assert r.status_code == 200
    d = r.get_json()
    assert d["import"]["scheduled"] == 161
    assert d["import"]["merged"] == 8 and d["import"]["renumbered"] == 3 and d["import"]["set_aside"] == 0
    assert d["validation"]["errors"] == []
    assert len(d["roster"]["rows"]) == 161
    assert d["month"]["label"].startswith("December")
    json.dumps(d, allow_nan=False)  # no NaN/Infinity slipped into the JSON


def test_sample_with_leave_uses_the_solver(client):
    d = _post(client, SAMPLE).get_json()
    assert d["engine"]["strategy"].upper().startswith("CP")
    assert d["validation"]["errors"] == []


@pytest.mark.parametrize("kind", ["roster", "complete", "report"])
def test_exports_open_as_workbooks(client, kind):
    r = client.post("/api/export", query_string={"year": 2026, "month": 12, "kind": kind, "ack": 1},
                    data=DUPES.read_bytes(), content_type="application/octet-stream")
    assert r.status_code == 200
    assert "2026_12" in r.headers["Content-Disposition"]
    assert openpyxl.load_workbook(io.BytesIO(r.data)).sheetnames


def test_roster_download_needs_the_gap_acknowledgement(client):
    r = client.post("/api/export", query_string={"year": 2026, "month": 12, "kind": "roster"},
                    data=DUPES.read_bytes(), content_type="application/octet-stream")
    assert r.status_code == 409
    assert "error" in r.get_json()


def test_bad_inputs_get_plain_messages(client):
    for body in (b"", b"not an excel file", b"PK\x03\x04 broken zip"):
        r = client.post("/api/generate", query_string={"year": 2026, "month": 12}, data=body,
                        content_type="application/octet-stream")
        assert r.status_code in (400, 415, 422)
        msg = r.get_json()["error"]
        assert msg and "Traceback" not in msg and "KeyError" not in msg
    r = _post(client, DUPES, month=13)
    assert r.status_code == 400


def test_limits_are_enforced(client, monkeypatch):
    monkeypatch.setattr(pipeline, "MAX_EMPLOYEES", 10)
    r = _post(client, DUPES)
    assert r.status_code == 413 and "10" in r.get_json()["error"]
    monkeypatch.setattr(pipeline, "MAX_UPLOAD_BYTES", 100)
    r = _post(client, DUPES)
    assert r.status_code == 413


def test_nothing_is_left_on_disk(client, tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    _post(client, DUPES)
    assert list(tmp_path.iterdir()) == []


def test_page_has_the_brand_and_no_placeholders(client):
    html = client.get("/").get_data(as_text=True)
    assert "{{" not in html.replace("${{", "")  # only template placeholders are checked, not JavaScript
    assert "data:image/svg+xml," in html and html.count("<svg") >= 5  # favicon, header logo, three leaf bullets
    assert "A fair, checked shift roster" in html


def test_vercel_entrypoint_resolves_to_the_flask_app():
    import importlib
    import tomllib

    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text())
    entry = cfg["tool"]["vercel"]["entrypoint"]
    module, _, attr = entry.partition(":")
    assert attr, "Vercel wants module:object, e.g. app:app"
    assert (ROOT / f"{module}.py").exists()
    assert getattr(importlib.import_module(module), attr) is app


def test_unknown_address_is_404_and_wrong_method_is_405(client):
    r = client.get("/no-such-page")
    assert r.status_code == 404 and r.get_json()["error"] == "There is no page at this address."
    r = client.get("/api/generate")
    assert r.status_code == 405 and "error" in r.get_json()
