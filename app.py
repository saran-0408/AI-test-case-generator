"""AI Test Case Generator - Flask application.

Run:  python app.py                  (uses the Docker sandbox)
      python app.py --local-sandbox  (restricted subprocess, trusted code only)
"""
import argparse
import json
import os
import re
import uuid
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, Response, abort, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

from backend.code_parser import CodeError, parse_code
from backend.function_analyzer import analyze_function
from backend.mock_generator import external_modules, find_dependencies
from backend.report_generator import EXPORTERS, build_report
from backend.safety import check_safety
from backend.test_executor import SandboxError, execute_tests, sandbox_mode
from backend.test_generator import generate_tests
from backend.type_model import cross_validation_accuracy

ROOT = Path(__file__).resolve().parent
FRONTEND, SAMPLES = ROOT / "frontend", ROOT / "samples"
ID_PATTERN = re.compile(r"^[0-9a-f]{12}$")


def create_app(data_dir=ROOT):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 512 * 1024
    app.config["TRUSTED_HOSTS"] = ["localhost", "127.0.0.1"]
    uploads, tests_dir, reports = (Path(data_dir) / n for n in
                                   ("uploads", "generated_tests", "reports"))
    for folder in (uploads, tests_dir, reports):
        folder.mkdir(parents=True, exist_ok=True)

    def check_id(value):
        if not isinstance(value, str) or not ID_PATTERN.match(value):
            abort(400, "Invalid project id.")
        return value

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400, "Expected a JSON object.")
        return data

    def load_project(project_id):
        path = uploads / f"{check_id(project_id)}.json"
        if not path.exists():
            abort(404, "Project not found. Submit your code again.")
        return json.loads(path.read_text(encoding="utf-8"))

    def analyse(source, filename):
        parsed = parse_code(source, filename)
        functions = []
        for info in parsed["functions"]:
            result = analyze_function(info)
            result["mocks"] = find_dependencies(info["node"], parsed["imports"])
            functions.append(result)
        return {"filename": filename, "line_count": parsed["line_count"],
                "functions": functions, "classes": parsed["classes"],
                "imports": parsed["imports"],
                "mocked_modules": external_modules(parsed["imports"]),
                "safety_problems": check_safety(parsed["tree"])}

    @app.before_request
    def same_origin_only():
        """Stop other websites from posting code to this local server."""
        origin = request.headers.get("Origin")
        if request.method == "POST" and origin and urlparse(origin).netloc != request.host:
            abort(403, "Cross-origin requests are not allowed.")

    @app.errorhandler(CodeError)
    def code_error(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(SandboxError)
    def sandbox_error(error):
        return jsonify(error=str(error)), 422

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    @app.errorhandler(Exception)
    def unexpected(error):
        app.logger.exception("Unexpected error")
        return jsonify(error=f"Unexpected server error: {type(error).__name__}"), 500

    @app.get("/")
    def home():
        return send_from_directory(FRONTEND, "index.html")

    @app.get("/<any('index.html','dashboard.html','style.css','script.js'):name>")
    def frontend_file(name):
        return send_from_directory(FRONTEND, name)

    @app.get("/api/status")
    def status():
        history = []
        for path in sorted(reports.glob("*.json"), key=os.path.getmtime, reverse=True):
            report = json.loads(path.read_text(encoding="utf-8"))
            history.append({"id": path.stem, **{k: report[k] for k in (
                "filename", "generated_at", "total", "passed", "failed", "errors",
                "success_percentage")}})
        return jsonify(sandbox=sandbox_mode(), history=history,
                       model_accuracy=round(cross_validation_accuracy() * 100, 1))

    @app.get("/api/samples")
    def samples():
        return jsonify([{"name": p.name, "code": p.read_text(encoding="utf-8")}
                        for p in sorted(SAMPLES.glob("*.py"))])

    @app.post("/api/upload")
    def upload():
        """Accept either a .py file (multipart) or pasted code (JSON)."""
        if request.files:
            file = request.files.get("file")
            if not file or not file.filename:
                abort(400, "Choose a file to upload.")
            if not file.filename.lower().endswith(".py"):
                raise CodeError("Only Python (.py) files are allowed.")
            try:
                source = file.read().decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise CodeError("The file is not valid UTF-8 text.") from exc
            filename = secure_filename(file.filename) or "module.py"
        else:
            data = body()
            source = data.get("code")
            filename = secure_filename(str(data.get("filename") or "")) or "pasted_code.py"
            if not isinstance(source, str):
                abort(400, "No code was provided.")
        if not filename.endswith(".py"):
            filename += ".py"
        analysis = analyse(source, filename)
        project_id = uuid.uuid4().hex[:12]
        (uploads / f"{project_id}.json").write_text(
            json.dumps({"filename": filename, "code": source}), encoding="utf-8")
        return jsonify(id=project_id, code=source, analysis=analysis)

    @app.get("/api/analyze/<project_id>")
    def analyze(project_id):
        project = load_project(project_id)
        return jsonify(analyse(project["code"], project["filename"]))

    def generate_for(data):
        project = load_project(data.get("id"))
        framework = data.get("framework", "pytest")
        if framework not in ("pytest", "unittest"):
            abort(400, "Framework must be pytest or unittest.")
        generated = generate_tests(parse_code(project["code"], project["filename"]), framework)
        return project, generated

    @app.post("/api/generate")
    def generate():
        data = body()
        _, generated = generate_for(data)
        (tests_dir / f"test_{data['id']}_{generated['framework']}.py").write_text(
            generated["code"], encoding="utf-8")
        return jsonify(generated)

    @app.post("/api/execute")
    def execute():
        data = body()
        project, generated = generate_for(data)
        execution = execute_tests(project["code"], generated)
        report = build_report(project["filename"], execution, generated["framework"])
        report_id = uuid.uuid4().hex[:12]
        (reports / f"{report_id}.json").write_text(EXPORTERS["json"][0](report), encoding="utf-8")
        return jsonify(id=report_id, **report)

    def load_report(report_id):
        path = reports / f"{check_id(report_id)}.json"
        if not path.exists():
            abort(404, "Report not found.")
        return json.loads(path.read_text(encoding="utf-8"))

    @app.get("/api/report/<report_id>")
    def view_report(report_id):
        return jsonify(id=report_id, **load_report(report_id))

    @app.get("/api/report/<report_id>/<fmt>")
    def download_report(report_id, fmt):
        if fmt not in EXPORTERS:
            abort(404, "Unknown report format.")
        export, mimetype = EXPORTERS[fmt]
        return Response(export(load_report(report_id)), mimetype=mimetype, headers={
            "Content-Disposition": f"attachment; filename=test_report_{report_id}.{fmt}",
            "X-Content-Type-Options": "nosniff"})

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AI Test Case Generator")
    parser.add_argument("--local-sandbox", action="store_true",
                        help="run tests in a restricted subprocess instead of Docker")
    parser.add_argument("--port", type=int, default=5000)
    options = parser.parse_args()
    if options.local_sandbox:
        os.environ["SANDBOX_MODE"] = "local"
    print(f"Sandbox mode: {sandbox_mode()}")
    print(f"Open http://127.0.0.1:{options.port}")
    create_app().run(host="127.0.0.1", port=options.port, debug=False)
