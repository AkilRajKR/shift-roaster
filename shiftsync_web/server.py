"""The HTTP interface: a Flask app (the `app` object Vercel looks for) with four small endpoints and the single web page.

Every endpoint is stateless. Responses are never cached, no uploaded data is logged, and every error is a short plain-language
sentence in {"error": ..., "details": [...]}.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from flask import Flask, Response, jsonify, request
from werkzeug.exceptions import HTTPException

from shiftsync import APP_NAME, __version__, brand

from . import WEB_VERSION, pipeline
from .pipeline import WebError

_STATIC = Path(__file__).resolve().parent / "static"
log = logging.getLogger("shiftflow.web")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = pipeline.MAX_UPLOAD_BYTES + 1024


def _no_store(resp: Response) -> Response:
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@app.after_request
def _headers(resp: Response) -> Response:
    return _no_store(resp)


@app.errorhandler(WebError)
def _web_error(exc: WebError):
    return jsonify({"error": str(exc), "details": exc.details}), exc.status


@app.errorhandler(413)
def _too_big(_exc):
    return jsonify({"error": f"That file is larger than {pipeline.MAX_UPLOAD_BYTES / 1e6:.1f} MB. Use the desktop app for "
                             "workbooks this large.", "details": []}), 413


@app.errorhandler(HTTPException)
def _http_error(exc: HTTPException):
    """Ordinary HTTP answers (404 page not found, 405 wrong method) keep their own status, in the same JSON shape."""
    text = {404: "There is no page at this address.", 405: "This address does not accept that kind of request."}
    return jsonify({"error": text.get(exc.code or 0, exc.name), "details": []}), exc.code


@app.errorhandler(Exception)
def _unexpected(exc: Exception):
    log.error("unexpected %s", type(exc).__name__)  # the class only: never the message, which could quote workbook cells
    return jsonify({"error": "Something unexpected went wrong while building the roster. Please try again; if it keeps "
                             "happening, use the desktop app.", "details": []}), 500


@lru_cache(maxsize=1)
def _page() -> str:
    """index.html with the shared brand mark filled in (one source for the desktop app and the web edition)."""
    html = (_STATIC / "index.html").read_text(encoding="utf-8")
    return (html.replace("{{FAVICON}}", brand.favicon_data_uri()).replace("{{LOGO}}", brand.logo_svg(40))
            .replace("{{LOGO_SMALL}}", brand.logo_svg(24)).replace("{{LEAF}}", brand.leaf_icon_svg(22)))


@app.get("/")
def index() -> Response:
    return Response(_page(), mimetype="text/html")


@app.get("/api/health")
def health():
    return jsonify({"ok": True, "app": APP_NAME, "version": __version__, "web": WEB_VERSION,
                    "limits": {"max_upload_mb": pipeline.MAX_UPLOAD_BYTES / 1e6, "max_employees": pipeline.MAX_EMPLOYEES}})


@app.get("/api/template")
def template() -> Response:
    resp = Response(pipeline.template_bytes(),
                    mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp.headers["Content-Disposition"] = 'attachment; filename="ShiftFlow_Employee_Template.xlsx"'
    return resp


def _run_from_request() -> pipeline.Run:
    y, m = pipeline.parse_month(request.args.get("year"), request.args.get("month"))
    return pipeline.run(request.get_data(cache=False), request.args.get("name", "employees"), y, m)


@app.post("/api/generate")
def generate():
    """Body: the .xlsx bytes. Query: year, month, name. Returns the whole result as JSON."""
    return jsonify(pipeline.summary(_run_from_request()))


@app.post("/api/export")
def export():
    """Body: the .xlsx bytes. Query: year, month, name, kind (roster | complete | report), ack (1 = staffing gaps seen)."""
    kind = request.args.get("kind", "roster")
    data, filename = pipeline.export_bytes(_run_from_request(), kind, request.args.get("ack") == "1")
    resp = Response(data, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp.headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp
