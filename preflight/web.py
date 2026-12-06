"""Minimal Flask UI: upload -> inspect -> report. Stateless: uploads are never written to disk."""
from __future__ import annotations

from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request, send_from_directory

from .explain import explain, llm_available
from .inspector import FAIL, PASS, REVIEW, PreflightError, inspect_pdf
from .profile import DEMO_PROFILE
from .samples import SAMPLES, ensure_samples

ROOT = Path(__file__).resolve().parent.parent
LABELS = {PASS: "Pass", FAIL: "Fail", REVIEW: "Needs review"}
HEADLINES = {
    PASS: "No problems found against the demo requirements.",
    FAIL: "Fix these before ordering prints.",
    REVIEW: "Nothing failed, but some things could not be verified.",
}


def create_app(samples_dir: str | Path | None = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
    sdir = ensure_samples(samples_dir or ROOT / "samples")

    def render_report(data: bytes, filename: str, use_llm: bool, sample: str | None = None):
        report = inspect_pdf(data, filename)
        ex = explain(report.findings, use_llm=use_llm)
        rank = {FAIL: 0, REVIEW: 1, PASS: 2}   # problems first within each page (stable sort)
        pages: dict[int, list] = {}
        for f in sorted(report.findings, key=lambda f: (f.page, rank[f.status])):
            pages.setdefault(f.page, []).append(f)
        return render_template("report.html", report=report, pages=pages, ex=ex, labels=LABELS,
                               headline=HEADLINES[report.verdict], profile=DEMO_PROFILE, sample=sample)

    def error_page(message: str, code: int = 400):
        return render_template("index.html", error=message, **index_ctx()), code

    def index_ctx():
        return dict(profile=DEMO_PROFILE, samples=SAMPLES, llm_available=llm_available())

    @app.get("/")
    def index():
        return render_template("index.html", error=None, **index_ctx())

    @app.post("/check")
    def check():
        upload = request.files.get("pdf")
        if upload is None or not upload.filename:
            return error_page("Choose a PDF file first.")
        try:
            return render_report(upload.read(), Path(upload.filename).name, bool(request.form.get("use_llm")))
        except PreflightError as exc:
            return error_page(str(exc))

    @app.get("/sample/<name>")
    def sample(name: str):
        if name not in SAMPLES:
            abort(404)
        return render_report((sdir / f"{name}.pdf").read_bytes(), f"{name}.pdf",
                             bool(request.args.get("llm")), sample=name)

    @app.get("/samples/<name>.pdf")
    def sample_pdf(name: str):
        if name not in SAMPLES:
            abort(404)
        return send_from_directory(sdir, f"{name}.pdf", mimetype="application/pdf")

    @app.post("/api/check")
    def api_check():
        upload = request.files.get("pdf")
        if upload is None:
            return jsonify(error="send the PDF as multipart field 'pdf'"), 400
        try:
            return jsonify(inspect_pdf(upload.read(), Path(upload.filename or "upload.pdf").name).to_dict())
        except PreflightError as exc:
            return jsonify(error=str(exc)), 400

    @app.errorhandler(413)
    def too_large(_):
        return error_page("That file is larger than the 25 MB limit.", 413)

    return app
