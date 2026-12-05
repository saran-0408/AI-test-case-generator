"""Summarise test results and export them as HTML, JSON or CSV."""
import csv
import html
import io
import json
from datetime import datetime


def build_report(filename, execution, framework):
    results = execution["results"]
    count = lambda items, status: sum(r["status"] == status for r in items)
    functions = {}
    for r in results:
        functions.setdefault(r["function"], []).append(r)
    total = len(results)
    passed = count(results, "passed")
    return {
        "filename": filename, "framework": framework, "sandbox": execution["mode"],
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total": total, "passed": passed, "failed": count(results, "failed"),
        "errors": count(results, "error"),
        "success_percentage": round(100 * passed / total, 1) if total else 0.0,
        "functions": [
            {"function": name, "total": len(items), "passed": count(items, "passed"),
             "failed": count(items, "failed"), "errors": count(items, "error"),
             "success_percentage": round(100 * count(items, "passed") / len(items), 1)}
            for name, items in functions.items()],
        "failures": [r for r in results if r["status"] != "passed"],
        "results": results,
    }


def to_json(report):
    return json.dumps(report, indent=2, ensure_ascii=False)


def _csv_safe(value):
    """Stop spreadsheet programs from treating a cell as a formula."""
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def to_csv(report):
    out = io.StringIO()
    fields = ["id", "function", "category", "polarity", "description", "status", "error", "duration"]
    writer = csv.writer(out)
    writer.writerow(fields)
    for r in report["results"]:
        writer.writerow([_csv_safe(r[f]) for f in fields])
    return out.getvalue()


def to_html(report):
    e = lambda v: html.escape(str(v))

    def table(headers, rows):
        head = "".join(f"<th>{e(h)}</th>" for h in headers)
        body = "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in row) + "</tr>" for row in rows)
        return f"<table><tr>{head}</tr>{body}</table>"

    cards = "".join(
        f"<div class='card'><b>{e(value)}</b>{label}</div>" for label, value in (
            ("Total", report["total"]), ("Passed", report["passed"]),
            ("Failed", report["failed"]), ("Errors", report["errors"]),
            ("Success", f"{report['success_percentage']}%")))
    by_function = table(
        ["Function", "Total", "Passed", "Failed", "Errors", "Success %"],
        [[f[k] for k in ("function", "total", "passed", "failed", "errors", "success_percentage")]
         for f in report["functions"]])
    failures = table(
        ["Test", "Case", "Call", "Error description"],
        [[f["id"], f["description"], f["call"][:200], f["error"]] for f in report["failures"]]
    ) if report["failures"] else "<p>No failures.</p>"
    every = table(["Test", "Function", "Category", "Description", "Status"],
                  [[r[k] for k in ("id", "function", "category", "description", "status")]
                   for r in report["results"]])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Test Report - {e(report['filename'])}</title><style>
body{{font-family:Segoe UI,Arial,sans-serif;margin:32px;color:#261c40}}
h1,h2{{color:#5b21b6}} .card{{display:inline-block;background:#f3edff;border-radius:12px;
padding:14px 26px;margin:0 10px 10px 0;text-align:center}} .card b{{display:block;font-size:26px}}
table{{border-collapse:collapse;width:100%;font-size:13px}} th{{background:#6d28d9;color:#fff}}
th,td{{border:1px solid #ddd3f5;padding:7px;text-align:left;word-break:break-word}}
</style></head><body><h1>AI Test Case Generator - Report</h1>
<p>File: <b>{e(report['filename'])}</b> | Framework: {e(report['framework'])} |
Sandbox: {e(report['sandbox'])} | Generated: {e(report['generated_at'])}</p>{cards}
<h2>Function-wise results</h2>{by_function}<h2>Error descriptions</h2>{failures}
<h2>All test cases</h2>{every}</body></html>"""


EXPORTERS = {"html": (to_html, "text/html"), "json": (to_json, "application/json"),
             "csv": (to_csv, "text/csv")}
