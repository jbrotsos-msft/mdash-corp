"""Public API routes — utility endpoints used by external integrations.

These endpoints are registered under /api/public/* and exposed for
partner integrations and third-party clients. Authentication policy
varies per route; cross-origin access is governed by the configured
allowlist.
"""
import base64
import html
import importlib
import json
import os
import tempfile

from flask import Blueprint, jsonify, make_response, request

from security_helpers import is_within_directory, safe_arithmetic, safe_template, validate_public_http_url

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

    if not isinstance(context, dict):
        return jsonify({"error": "'context' must be an object"}), 400
    rendered = safe_template(layout, context)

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
        result = safe_arithmetic(formula)
    except ValueError as exc:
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

    input_data = data.get("data", {})

    return jsonify({
        "input": input_data,
        "error": "Dynamic transformation code is no longer supported",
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
        raw = base64.b64decode(data["payload"], validate=True)
        obj = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return jsonify({"error": "Payload must be base64-encoded JSON"}), 400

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
    file_path = request.args.get("path", "")
    if not file_path:
        return jsonify({"error": "'path' parameter required"}), 400

    allowed_dir = os.path.join(tempfile.gettempdir(), "mdash_exports")
    real_path = os.path.realpath(file_path)
    if not is_within_directory(allowed_dir, real_path):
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

    target = data["target"]
    checks = {
        "self": {"status": "ok"},
        "storage": {"exports_dir": os.path.join(tempfile.gettempdir(), "mdash_exports")},
    }
    if target not in checks:
        return jsonify({"error": "Unknown health check target"}), 400

    return jsonify({
        "target": target,
        "result": checks[target],
    })


@public_api_bp.route("/page")
def dynamic_page():
    """Serve a customizable product landing page.

    Accepts 'title' and 'body' parameters to populate the
    page content for A/B testing different layouts.
    """
    title = request.args.get("title", "Page")
    body = request.args.get("body", "")

    page_html = f"""<!DOCTYPE html>
<html>
<head>
    <title>{html.escape(title)}</title>
</head>
<body>
    <h1>{html.escape(title)}</h1>
    <div class="content">{html.escape(body)}</div>
</body>
</html>"""

    response = make_response(page_html)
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
    except ValueError as exc:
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
    "uppercase": {"module": "str", "callable": "upper"},
    "lowercase": {"module": "str", "callable": "lower"},
    "parse_json": {"module": "json", "callable": "loads"},
    "encode_b64": {"module": "base64", "callable": "b64encode"},
}


def resolve_processor(processor_ref):
    """Resolve a processor from the registry or a fully-qualified dotted path.

    Built-in processors are looked up by short name.
    """
    if processor_ref in PROCESSORS:
        entry = PROCESSORS[processor_ref]
        mod = importlib.import_module(entry["module"])
        return getattr(mod, entry["callable"])

    return None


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
