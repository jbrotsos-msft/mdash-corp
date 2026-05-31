"""Public API routes — utility endpoints used by external integrations.

These endpoints are registered under /api/public/* and exposed for
partner integrations and third-party clients. Authentication policy
varies per route; cross-origin access is governed by the configured
allowlist.
"""
import ast
import base64
import binascii
import ipaddress
import json
import operator
import os
import socket
import subprocess
import tempfile
from urllib.parse import urlparse

from flask import Blueprint, jsonify, make_response, request
from jinja2 import StrictUndefined, TemplateError
from jinja2.sandbox import SandboxedEnvironment

public_api_bp = Blueprint("public_api", __name__)

LAYOUT_ENV = SandboxedEnvironment(autoescape=True, undefined=StrictUndefined)
LAYOUT_ENV.globals.clear()


# AST-based safe arithmetic evaluator
_ALLOWED_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_ALLOWED_UNARYOPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _eval_formula_node(node):
    if isinstance(node, ast.Expression):
        return _eval_formula_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
        return _ALLOWED_BINOPS[type(node.op)](
            _eval_formula_node(node.left),
            _eval_formula_node(node.right),
        )
    if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARYOPS:
        return _ALLOWED_UNARYOPS[type(node.op)](_eval_formula_node(node.operand))
    raise ValueError("unsupported formula")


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
        return jsonify({"error": "'context' field must be an object"}), 400

    try:
        template = LAYOUT_ENV.from_string(layout)
        rendered = template.render(**context)
    except TemplateError:
        return jsonify({"error": "Invalid layout template"}), 400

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
    if not isinstance(formula, str) or len(formula) > 256:
        return jsonify({"error": "Invalid formula"}), 400

    try:
        parsed = ast.parse(formula, mode="eval")
        result = _eval_formula_node(parsed)
    except (SyntaxError, ValueError, TypeError, ZeroDivisionError):
        return jsonify({"error": "Invalid formula"}), 400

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

    mapping = data.get("mapping")
    input_data = data.get("data", {})

    if not isinstance(mapping, dict) or not mapping:
        return jsonify({"error": "'mapping' field must be a non-empty object"}), 400

    if not isinstance(input_data, dict):
        return jsonify({"error": "'data' field must be an object"}), 400

    result = {}
    for output_key, source_key in mapping.items():
        if not isinstance(output_key, str) or not isinstance(source_key, str):
            return jsonify({"error": "mapping keys and values must be strings"}), 400
        result[output_key] = input_data.get(source_key)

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
        raw = base64.b64decode(data["payload"], validate=True)
        obj = json.loads(raw.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        return jsonify({"error": "invalid JSON payload"}), 400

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
    allowed_base = os.path.realpath(allowed_dir)
    real_path = os.path.realpath(file_path)
    try:
        if os.path.commonpath([allowed_base, real_path]) != allowed_base:
            return jsonify({"error": "Access denied — path outside allowed directory"}), 403
    except ValueError:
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
    if not isinstance(target, str):
        return jsonify({"error": "'target' must be a string"}), 400

    allowed_checks = {
        "uptime": ["uptime"],
        "disk": ["df", "-h"],
        "memory": ["free", "-m"],
    }

    cmd = allowed_checks.get(target)
    if cmd is None:
        return jsonify({"error": "unsupported target"}), 400

    result = subprocess.run(
        cmd,
        shell=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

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
        if (resolved_ip.is_private or resolved_ip.is_loopback
                or resolved_ip.is_reserved or resolved_ip.is_link_local):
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
MAX_PIPELINE_STEPS = 8
PROCESSORS = {
    "uppercase": str.upper,
    "lowercase": str.lower,
    "parse_json": json.loads,
    "encode_b64": base64.b64encode,
}


def resolve_processor(processor_ref):
    """Resolve a processor from the fixed allowlist.

    Only processors explicitly listed in PROCESSORS are accessible.
    Dynamic module imports are not supported.
    """
    if not isinstance(processor_ref, str):
        return None
    func = PROCESSORS.get(processor_ref)
    return func if callable(func) else None


@public_api_bp.route("/process", methods=["POST"])
def process_data():
    """Run a data processor on the provided input.

    Accepts a processor name from the built-in allowlist and input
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
        if len(processor_ref) > MAX_PIPELINE_STEPS:
            return jsonify({"error": "Too many processors"}), 400
        current = input_data
        for ref in processor_ref:
            if not isinstance(ref, str):
                return jsonify({"error": "Processor names must be strings"}), 400
            func = resolve_processor(ref)
            if not func:
                return jsonify({"error": f"Unknown processor: {ref}"}), 400
            current = func(current)
        result = current
    else:
        if not isinstance(processor_ref, str):
            return jsonify({"error": "Processor name must be a string"}), 400
        func = resolve_processor(processor_ref)
        if not func:
            return jsonify({"error": f"Unknown processor: {processor_ref}"}), 400
        result = func(input_data)

    return jsonify({
        "processor": processor_ref,
        "result": str(result),
    })
