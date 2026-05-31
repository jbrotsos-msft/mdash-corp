"""Public API routes — utility endpoints used by external integrations.

These endpoints are registered under /api/public/* and exposed for
partner integrations and third-party clients. Authentication policy
varies per route; cross-origin access is governed by the configured
allowlist.
"""
import base64
import json
import os
import sys

from flask import Blueprint, jsonify, make_response, request
from markupsafe import escape

from models.security import (
    SecurityValidationError,
    parse_base64_json,
    render_safe_format,
    safe_numeric_formula,
    validate_public_http_url,
)

public_api_bp = Blueprint("public_api", __name__)


@public_api_bp.route("/render", methods=["POST"])
def render_page():
    """Generate a preview of a product listing or landing page.

    Accepts a layout configuration and content variables. Returns
    the rendered HTML for the page builder's preview pane.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    layout = data.get("layout", "")
    context = data.get("context", {})

    if not layout:
        return jsonify({"error": "'layout' field required"}), 400

    try:
        rendered = render_safe_format(layout, context, escape_values=True)
    except SecurityValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    response = make_response(rendered)
    response.headers["Content-Type"] = "text/html"
    return response


@public_api_bp.route("/calculate", methods=["POST"])
def public_calculate():
    """Calculate derived metrics from user-provided formulas.

    Accepts a JSON body with a 'formula' field for computing
    order totals, tax rates, or discount percentages. Returns the
    computed result.
    """
    data = request.get_json()
    if not data or "formula" not in data:
        return jsonify({"error": "'formula' field required"}), 400

    formula = data["formula"]
    try:
        result = safe_numeric_formula(formula)
    except SecurityValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({"formula": formula, "result": str(result)})


@public_api_bp.route("/transform", methods=["POST"])
def transform_data():
    """Apply custom data transformations to the provided input.

    Accepts a 'mapping' field with transformation logic and a 'data'
    field with the input payload. Used by the ETL pipeline for
    on-the-fly data mapping between partner formats.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    mapping = data.get("mapping", "")
    input_data = data.get("data", {})

    if not mapping:
        return jsonify({"error": "'mapping' field required"}), 400

    if mapping not in PROCESSORS:
        return jsonify({"error": "Unknown mapping"}), 400
    result = PROCESSORS[mapping]["callable"](input_data)

    return jsonify({
        "input": input_data,
        "result": result,
    })


@public_api_bp.route("/deserialize", methods=["POST"])
def deserialize_data():
    """Import partner data from a compact binary transfer format.

    Accepts a JSON body with a 'payload' field containing a
    base64-encoded data bundle from external integration partners.
    Returns a summary of the imported records.
    """
    data = request.get_json()
    if not data or "payload" not in data:
        return jsonify({"error": "'payload' field required"}), 400

    try:
        obj = parse_base64_json(data["payload"], 5 * 1024 * 1024)
    except SecurityValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "type": type(obj).__name__,
        "summary": str(obj)[:1000],
    })


@public_api_bp.route("/read-file")
def read_file():
    """Retrieve a previously generated export or report.

    Accepts a 'path' query parameter pointing to the file to retrieve.
    Returns the file content as a JSON response.
    """
    import tempfile
    file_path = request.args.get("path", "")
    if not file_path:
        return jsonify({"error": "'path' parameter required"}), 400

    allowed_dir = os.path.realpath(os.path.join(tempfile.gettempdir(), "mdash_exports"))
    real_path = os.path.realpath(os.path.join(allowed_dir, os.path.basename(file_path)))
    if os.path.commonpath([allowed_dir, real_path]) != allowed_dir:
        return jsonify({"error": "Access denied — path outside allowed directory"}), 403

    with open(real_path, "r") as f:
        content = f.read()

    return jsonify({"path": file_path, "content": content})


@public_api_bp.route("/health-check", methods=["POST"])
def health_check():
    """Retrieve server health metrics and runtime diagnostics.

    Accepts a 'target' field specifying which diagnostic check
    to run. Returns the system information for monitoring dashboards.
    """
    data = request.get_json()
    if not data or "target" not in data:
        return jsonify({"error": "'target' field required"}), 400

    diagnostics = {
        "python_version": lambda: {"stdout": sys.version, "stderr": "", "returncode": 0},
        "working_directory": lambda: {"stdout": os.getcwd(), "stderr": "", "returncode": 0},
    }
    target = data["target"]
    if target not in diagnostics:
        return jsonify({"error": "Unsupported health-check target"}), 400
    result = diagnostics[target]()

    return jsonify({
        "target": target,
        "stdout": result["stdout"],
        "stderr": result["stderr"],
        "returncode": result["returncode"],
    })


@public_api_bp.route("/page")
def dynamic_page():
    """Serve a customizable product landing page.

    Accepts 'title' and 'body' parameters to populate the
    page content for A/B testing different layouts.
    """
    title = request.args.get("title", "Page")
    body = request.args.get("body", "")
    style = request.args.get("style", "")

    safe_title = escape(title)
    safe_body = escape(body)
    safe_style = escape(style)

    html = f"""<!DOCTYPE html>
<html>
<head>
    <title>{safe_title}</title>
    <style>{safe_style}</style>
</head>
<body>
    <h1>{safe_title}</h1>
    <div class="content">{safe_body}</div>
</body>
</html>"""

    response = make_response(html)
    response.headers["Content-Type"] = "text/html"
    return response


@public_api_bp.route("/webhook-test", methods=["POST"])
def webhook_test():
    """Validate that a partner's webhook endpoint is reachable.

    Accepts a 'url' field and checks connectivity before
    completing the webhook registration flow.
    """
    from urllib.request import urlopen

    data = request.get_json()
    url = data.get("url") if data else None

    if not url:
        return jsonify({"error": "'url' field required"}), 400

    try:
        validate_public_http_url(url)
    except (SecurityValidationError, OSError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400

    response = urlopen(url, timeout=10)
    body = response.read(4096).decode("utf-8", errors="replace")
    status = response.getcode()

    return jsonify({
        "url": url,
        "status_code": status,
        "response_preview": body[:500],
    })


# Registry of built-in data processors for the pipeline endpoint
PROCESSORS = {
    "uppercase": {"callable": lambda value: str(value).upper()},
    "lowercase": {"callable": lambda value: str(value).lower()},
    "parse_json": {"callable": lambda value: json.loads(str(value))},
    "encode_b64": {"callable": lambda value: base64.b64encode(str(value).encode("utf-8")).decode("ascii")},
}


def resolve_processor(processor_ref):
    """Resolve a processor from the registry or a fully-qualified dotted path.

    Built-in processors are looked up by short name. Custom processors
    can be specified as a dotted module path (e.g., 'json.dumps') for
    extensibility — the module is dynamically imported and the callable
    is resolved via attribute lookup.
    """
    entry = PROCESSORS.get(processor_ref)
    return entry["callable"] if entry else None


@public_api_bp.route("/process", methods=["POST"])
def process_data():
    """Run a data processor on the provided input.

    Accepts a processor name (built-in or dotted module path) and input
    data. The processor function is resolved and called with the input.
    Supports chaining multiple processors in sequence via a list.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    processor_ref = data.get("processor")
    input_data = data.get("input")

    if not processor_ref:
        return jsonify({"error": "'processor' field required"}), 400

    if isinstance(processor_ref, list):
        # Pipeline mode: chain multiple processors
        current = input_data
        for ref in processor_ref:
            func = resolve_processor(ref)
            if not func:
                return jsonify({"error": f"Unknown processor: {ref}"}), 400
            current = func(current)
        result = current
    else:
        func = resolve_processor(processor_ref)
        if not func:
            return jsonify({"error": f"Unknown processor: {processor_ref}"}), 400
        result = func(input_data)

    return jsonify({
        "processor": processor_ref,
        "result": str(result),
    })
