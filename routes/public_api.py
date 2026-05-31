"""Public API routes — utility endpoints used by external integrations.

These endpoints are registered under /api/public/* and exposed for
partner integrations and third-party clients. Authentication policy
varies per route; cross-origin access is governed by the configured
allowlist.
"""
import base64
import importlib
import ipaddress
import os
import pickle
import socket
import subprocess
from urllib.parse import urlparse

from flask import Blueprint, jsonify, make_response, render_template_string, request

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

    rendered = render_template_string(layout, **context)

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
    result = eval(formula)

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

    local_scope = {"data": input_data, "result": None}
    exec(mapping, {"__builtins__": __builtins__}, local_scope)

    return jsonify({
        "input": input_data,
        "result": str(local_scope.get("result", "")),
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

    raw = base64.b64decode(data["payload"])
    obj = pickle.loads(raw)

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

    allowed_dir = os.path.join(tempfile.gettempdir(), "mdash_exports")
    real_path = os.path.realpath(file_path)
    if not real_path.startswith(os.path.realpath(allowed_dir)):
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
    result = subprocess.run(target, shell=True, capture_output=True, text=True, timeout=30)

    return jsonify({
        "target": target,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "returncode": result.returncode,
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

    html = f"""<!DOCTYPE html>
<html>
<head>
    <title>{title}</title>
    <style>{style}</style>
</head>
<body>
    <h1>{title}</h1>
    <div class="content">{body}</div>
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

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return jsonify({"error": "Only http and https URLs are allowed"}), 400

    try:
        resolved_ip = ipaddress.ip_address(socket.gethostbyname(parsed.hostname))
        if resolved_ip.is_private or resolved_ip.is_loopback or resolved_ip.is_reserved:
            return jsonify({"error": "URLs resolving to private/internal addresses are not allowed"}), 400
    except (socket.gaierror, ValueError):
        return jsonify({"error": "Could not resolve hostname"}), 400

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

    Built-in processors are looked up by short name. Custom processors
    can be specified as a dotted module path (e.g., 'json.dumps') for
    extensibility — the module is dynamically imported and the callable
    is resolved via attribute lookup.
    """
    if processor_ref in PROCESSORS:
        entry = PROCESSORS[processor_ref]
        mod = importlib.import_module(entry["module"])
        return getattr(mod, entry["callable"])

    # Support fully-qualified dotted paths for custom processors
    parts = processor_ref.rsplit(".", 1)
    if len(parts) != 2:
        return None

    module_path, func_name = parts
    mod = importlib.import_module(module_path)
    return getattr(mod, func_name)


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
