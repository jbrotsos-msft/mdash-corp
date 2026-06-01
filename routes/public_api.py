"""Public API routes — utility endpoints used by external integrations.

These endpoints are registered under /api/public/* and exposed for
partner integrations and third-party clients. Authentication policy
varies per route; cross-origin access is governed by the configured
allowlist.
"""
import ast
import base64
import binascii
import html
import ipaddress
import json
import operator
import os
import re
import socket
import subprocess
import tempfile
from string import Template
from urllib.parse import urlparse

from flask import Blueprint, jsonify, make_response, request

public_api_bp = Blueprint("public_api", __name__)


# ----- Helpers ---------------------------------------------------------

_SAFE_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_FORMULA_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_FORMULA_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _safe_eval_formula(expr):
    """Evaluate an arithmetic expression over numeric literals.

    Only number literals, parentheses, and the four basic arithmetic
    operators (plus modulo, integer division, and exponentiation) are
    supported. Anything else — names, attribute access, calls, lambdas
    — raises ``ValueError``.
    """
    if not isinstance(expr, str):
        raise ValueError("formula must be a string")
    if len(expr) > 256:
        raise ValueError("formula too long")

    tree = ast.parse(expr, mode="eval")

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _FORMULA_BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and (
                abs(left) > 1e6 or abs(right) > 64
            ):
                raise ValueError("exponent out of range")
            return _FORMULA_BIN_OPS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _FORMULA_UNARY_OPS:
            return _FORMULA_UNARY_OPS[type(node.op)](_eval(node.operand))
        raise ValueError("unsupported expression")

    return _eval(tree)


def _is_unsafe_ip(addr):
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_reserved
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_unspecified
    )


# ----- Routes ----------------------------------------------------------


@public_api_bp.route("/render", methods=["POST"])
def render_page():
    """Generate a preview of a product listing or landing page.

    Substitutes ``$name`` placeholders in the provided layout using
    ``string.Template.safe_substitute``. The previous implementation
    invoked Jinja's ``render_template_string`` on attacker-controlled
    input, which permitted server-side template injection.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    layout = data.get("layout", "")
    context = data.get("context", {})

    if not layout or not isinstance(layout, str):
        return jsonify({"error": "'layout' field required"}), 400

    if not isinstance(context, dict):
        return jsonify({"error": "'context' must be an object"}), 400

    safe_context = {}
    for key, value in context.items():
        if not isinstance(key, str) or not _SAFE_KEY_RE.match(key):
            return jsonify({"error": f"Invalid context key: {key!r}"}), 400
        safe_context[key] = html.escape(str(value))

    rendered = Template(layout).safe_substitute(safe_context)

    response = make_response(rendered)
    response.headers["Content-Type"] = "text/html"
    return response


@public_api_bp.route("/calculate", methods=["POST"])
def public_calculate():
    """Calculate derived metrics from user-provided formulas.

    Evaluates a numeric expression with an AST allowlist. ``eval`` is
    not used.
    """
    data = request.get_json()
    if not data or "formula" not in data:
        return jsonify({"error": "'formula' field required"}), 400

    formula = data["formula"]
    try:
        result = _safe_eval_formula(formula)
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError) as exc:
        return jsonify({"error": f"Invalid formula: {exc}"}), 400

    return jsonify({"formula": formula, "result": str(result)})


@public_api_bp.route("/transform", methods=["POST"])
def transform_data():
    """Apply a structured field mapping to the provided input.

    Accepts a ``mapping`` object whose keys are output field names and
    whose values are either:

      * a string that is the source field name in ``data``, or
      * an object ``{"source": <field>, "default": <value>}``.

    The previous implementation passed the mapping to ``exec``, which
    permitted arbitrary code execution. A declarative mapping eliminates
    that class of vulnerability entirely.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    mapping = data.get("mapping")
    input_data = data.get("data", {})

    if not isinstance(mapping, dict):
        return jsonify({"error": "'mapping' must be an object"}), 400

    if not isinstance(input_data, dict):
        return jsonify({"error": "'data' must be an object"}), 400

    result = {}
    for out_key, spec in mapping.items():
        if not isinstance(out_key, str) or not _SAFE_KEY_RE.match(out_key):
            return jsonify({"error": f"Invalid output key: {out_key!r}"}), 400

        if isinstance(spec, str):
            source = spec
            default = None
        elif isinstance(spec, dict):
            source = spec.get("source")
            default = spec.get("default")
        else:
            return jsonify({"error": f"Invalid mapping for {out_key!r}"}), 400

        if not isinstance(source, str):
            return jsonify({"error": f"Invalid source for {out_key!r}"}), 400

        result[out_key] = input_data.get(source, default)

    return jsonify({"input": input_data, "result": result})


@public_api_bp.route("/deserialize", methods=["POST"])
def deserialize_data():
    """Import partner data from a JSON payload.

    Accepts a base64-encoded JSON document. The previous implementation
    used ``pickle.loads``, which executes arbitrary code embedded in
    the payload. JSON is parsed strictly with size limits.
    """
    data = request.get_json()
    if not data or "payload" not in data:
        return jsonify({"error": "'payload' field required"}), 400

    encoded = data["payload"]
    if not isinstance(encoded, str) or len(encoded) > 4 * 1024 * 1024:
        return jsonify({"error": "Invalid payload"}), 400

    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return jsonify({"error": "Payload must be valid base64"}), 400

    if len(raw) > 2 * 1024 * 1024:
        return jsonify({"error": "Decoded payload too large"}), 413

    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return jsonify({"error": f"Invalid JSON payload: {exc}"}), 400

    if not isinstance(obj, (dict, list)):
        return jsonify({"error": "Payload must decode to an object or array"}), 400

    return jsonify({
        "type": type(obj).__name__,
        "summary": json.dumps(obj)[:1000],
    })


@public_api_bp.route("/read-file")
def read_file():
    """Retrieve a previously generated export or report.

    Accepts a 'path' query parameter pointing to the file to retrieve.
    The path must resolve under the ``mdash_exports`` directory; the
    containment check appends ``os.sep`` so that, for example,
    ``/tmp/mdash_exports_evil/file`` cannot pass.
    """
    file_path = request.args.get("path", "")
    if not file_path:
        return jsonify({"error": "'path' parameter required"}), 400

    allowed_dir = os.path.realpath(
        os.path.join(tempfile.gettempdir(), "mdash_exports")
    )
    allowed_prefix = allowed_dir + os.sep
    real_path = os.path.realpath(file_path)

    if real_path != allowed_dir and not real_path.startswith(allowed_prefix):
        return jsonify({"error": "Access denied — path outside allowed directory"}), 403

    if not os.path.isfile(real_path):
        return jsonify({"error": "File not found"}), 404

    with open(real_path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read(64 * 1024)

    return jsonify({"path": file_path, "content": content})


# Allowlisted diagnostic checks. The caller selects one by name and the
# server runs the corresponding argv list with ``shell=False``.
_HEALTH_CHECKS = {
    "uptime": ["uptime"],
    "disk": ["df", "-h"],
    "memory": ["free", "-m"],
}


@public_api_bp.route("/health-check", methods=["POST"])
def health_check():
    """Retrieve server health metrics and runtime diagnostics.

    The caller selects one of the named diagnostic checks. Arbitrary
    commands are not accepted.
    """
    data = request.get_json()
    if not data or "target" not in data:
        return jsonify({"error": "'target' field required"}), 400

    target = data["target"]
    argv = _HEALTH_CHECKS.get(target)
    if argv is None:
        return jsonify({
            "error": "Unknown target",
            "allowed": sorted(_HEALTH_CHECKS),
        }), 400

    try:
        result = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return jsonify({"error": str(exc)}), 500

    return jsonify({
        "target": target,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "returncode": result.returncode,
    })


_STYLE_RE = re.compile(r"^[A-Za-z0-9_\-#.,:;()/%\s]*$")


@public_api_bp.route("/page")
def dynamic_page():
    """Serve a customizable product landing page.

    All caller-controlled values are HTML-escaped before substitution.
    The ``style`` parameter is additionally restricted to a small CSS-
    safe character class so that values cannot break out of the
    ``<style>`` element.
    """
    title = html.escape(request.args.get("title", "Page"))
    body = html.escape(request.args.get("body", ""))
    style = request.args.get("style", "")
    if not _STYLE_RE.match(style or ""):
        style = ""

    page = f"""<!DOCTYPE html>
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

    response = make_response(page)
    response.headers["Content-Type"] = "text/html"
    return response


@public_api_bp.route("/webhook-test", methods=["POST"])
def webhook_test():
    """Validate that a partner's webhook endpoint is registrable.

    The previous implementation issued an outbound HTTP request to a
    hostname controlled by the caller, which is the canonical SSRF
    primitive. We now perform DNS resolution only, reject any resolved
    address that is not on a public range, and leave the actual
    callback to an out-of-band worker that pins the connection to the
    validated IP.
    """
    data = request.get_json()
    url = data.get("url") if data else None

    if not url:
        return jsonify({"error": "'url' field required"}), 400

    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return jsonify({"error": "Only http and https URLs are allowed"}), 400

    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addrinfo = socket.getaddrinfo(
            parsed.hostname,
            port,
            type=socket.SOCK_STREAM,
        )
        resolved_ips = {ipaddress.ip_address(item[4][0]) for item in addrinfo}
        if not resolved_ips:
            raise ValueError("No addresses resolved")
        for resolved_ip in resolved_ips:
            if _is_unsafe_ip(resolved_ip):
                return jsonify({
                    "error": "URLs resolving to non-public addresses are not allowed",
                }), 400
    except (socket.gaierror, ValueError):
        return jsonify({"error": "Could not resolve hostname"}), 400

    return jsonify({
        "url": url,
        "status": "queued_for_validation",
    })


# Registry of allowed processors. Each entry is an explicit callable —
# the caller cannot select an arbitrary attribute of an arbitrary module.
_ALLOWED_PROCESSORS = {
    "uppercase": lambda v: str(v).upper(),
    "lowercase": lambda v: str(v).lower(),
    "parse_json": lambda v: json.loads(v) if isinstance(v, (str, bytes, bytearray)) else None,
    "encode_b64": lambda v: base64.b64encode(
        v.encode("utf-8") if isinstance(v, str) else bytes(v)
    ).decode("ascii"),
}


def resolve_processor(processor_ref):
    """Look up a named processor in the allowlist."""
    if isinstance(processor_ref, str):
        return _ALLOWED_PROCESSORS.get(processor_ref)
    return None


@public_api_bp.route("/process", methods=["POST"])
def process_data():
    """Run a data processor on the provided input.

    Only processors listed in the server-side allowlist can be
    invoked. Dotted module paths are no longer accepted.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    processor_ref = data.get("processor")
    input_data = data.get("input")

    if not processor_ref:
        return jsonify({"error": "'processor' field required"}), 400

    try:
        if isinstance(processor_ref, list):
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
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        return jsonify({"error": f"Processor failed: {exc}"}), 400

    return jsonify({
        "processor": processor_ref,
        "result": str(result),
    })
