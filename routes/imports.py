"""Data import routes.

Provides ingestion endpoints used by partner integrations to push
inventory, order, and metrics data into the platform.
"""
import ast
import base64
import binascii
import json
import operator as op
import os

from flask import Blueprint, current_app, jsonify, request
from lxml import etree

from models.auth import require_auth

imports_bp = Blueprint("imports", __name__)

# Resource bounds for the binary import path. ``MAX_CONTENT_LENGTH`` on
# the Flask app caps the raw HTTP body; the values below cap the
# decoded base64 buffer to a small, well-defined size.
MAX_BINARY_RAW_LEN = 4 * 1024 * 1024
MAX_BINARY_B64_LEN = ((MAX_BINARY_RAW_LEN + 2) // 3) * 4
MAX_XML_BYTES = 1 * 1024 * 1024


# Allowlists for safe arithmetic evaluation of metric formulas.
_ALLOWED_BINOPS = {
    ast.Add: op.add,
    ast.Sub: op.sub,
    ast.Mult: op.mul,
    ast.Div: op.truediv,
    ast.FloorDiv: op.floordiv,
    ast.Mod: op.mod,
    ast.Pow: op.pow,
}

_ALLOWED_UNARYOPS = {
    ast.UAdd: op.pos,
    ast.USub: op.neg,
}


def _safe_eval_formula(expr):
    """Evaluate ``expr`` as a numeric formula using an AST allowlist."""
    if not isinstance(expr, str):
        raise ValueError("formula must be a string")

    tree = ast.parse(expr, mode="eval")

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
            return _ALLOWED_BINOPS[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARYOPS:
            return _ALLOWED_UNARYOPS[type(node.op)](_eval(node.operand))
        raise ValueError("unsupported formula syntax")

    return _eval(tree)


@imports_bp.route("/xml", methods=["POST"])
@require_auth
def import_xml():
    """Import product or order data from an XML payload.

    Parses the XML body and extracts item records. Supports standard
    XML with nested elements for batch data import.
    """
    data = request.get_json()
    if not data or "xml_data" not in data:
        return jsonify({"error": "'xml_data' field required"}), 400

    xml_data = data["xml_data"]
    if not isinstance(xml_data, str):
        return jsonify({"error": "'xml_data' must be a string"}), 400

    xml_bytes = xml_data.encode("utf-8")
    if len(xml_bytes) > MAX_XML_BYTES or "<!DOCTYPE" in xml_data.upper():
        return jsonify({"error": "DTD and oversized XML are not supported"}), 400

    # Disable entity resolution, DTD loading, and network access. This
    # blocks XXE, billion-laughs entity expansion, and SSRF via the
    # XML parser.
    parser = etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        dtd_validation=False,
    )
    try:
        root = etree.fromstring(xml_bytes, parser)
    except etree.XMLSyntaxError as exc:
        return jsonify({"error": f"Invalid XML: {exc}"}), 400

    items = []
    for element in root.iter():
        if element.text and element.text.strip():
            items.append({
                "tag": element.tag,
                "text": element.text.strip(),
                "attributes": dict(element.attrib),
            })

    return jsonify({
        "message": "XML imported successfully",
        "root_tag": root.tag,
        "items_found": len(items),
        "items": items,
    })


@imports_bp.route("/calculate", methods=["POST"])
@require_auth
def compute_metrics():
    """Compute derived metrics for report generation.

    Accepts formula expressions used by the BI dashboard to
    calculate aggregates, percentages, and trend indicators.
    """
    data = request.get_json()
    if not data or "formula" not in data:
        return jsonify({"error": "'formula' field required"}), 400

    formula = data["formula"]
    if not isinstance(formula, str):
        return jsonify({"error": "'formula' must be a string"}), 400

    try:
        result = _safe_eval_formula(formula)
    except (SyntaxError, TypeError, ValueError, ZeroDivisionError):
        return jsonify({"error": "Invalid formula"}), 400

    return jsonify({
        "formula": formula,
        "result": str(result),
    })


@imports_bp.route("/binary", methods=["POST"])
@require_auth
def import_binary():
    """Import bulk inventory data from warehouse management systems.

    Accepts base64-encoded UTF-8 JSON bundles from partner WMS
    integrations. The legacy ``marshal``-based format is no longer
    accepted because it permits arbitrary code execution during
    deserialization.
    """
    data = request.get_json()
    if not data or "payload" not in data:
        return jsonify({"error": "'payload' field required (base64-encoded)"}), 400

    encoded = data["payload"]
    if not isinstance(encoded, str):
        return jsonify({"error": "'payload' must be a base64 string"}), 400
    if len(encoded) > MAX_BINARY_B64_LEN:
        return jsonify({"error": "'payload' too large"}), 413

    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return jsonify({"error": "invalid base64 payload"}), 400

    if len(raw) > MAX_BINARY_RAW_LEN:
        return jsonify({"error": "decoded payload too large"}), 413

    try:
        imported = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return jsonify({"error": "payload must be base64-encoded UTF-8 JSON"}), 400

    if not isinstance(imported, (dict, list)):
        return jsonify({"error": "payload must decode to a JSON object or array"}), 400

    return jsonify({
        "message": "Binary data imported",
        "type": type(imported).__name__,
        "summary": str(imported)[:500],
    })


@imports_bp.route("/debug-config")
@require_auth
def debug_config():
    """Return application runtime configuration for monitoring.

    Provides configuration values used by the operations team
    to verify deployment settings and troubleshoot issues.
    """
    config_data = {
        "app_name": current_app.name,
        "debug": current_app.debug,
        "server_name": current_app.config.get("SERVER_NAME"),
        "env": os.environ.get("FLASK_ENV", "production"),
        "python_version": os.sys.version,
        "working_directory": os.getcwd(),
    }

    return jsonify({"config": config_data})


@imports_bp.route("/report-metrics", methods=["POST"])
@require_auth
def report_metrics():
    """Generate dynamic report metrics from order data.

    Accepts a numeric formula expression that is evaluated using an
    AST allowlist; references to ``orders`` and ``users`` are no
    longer supported because they previously enabled arbitrary code
    execution through ``eval()``.
    """
    data = request.get_json()
    if not data or "formula" not in data:
        return jsonify({"error": "'formula' field required"}), 400

    formula = data["formula"]
    if not isinstance(formula, str):
        return jsonify({"error": "'formula' must be a string"}), 400

    try:
        result = _safe_eval_formula(formula)
    except (SyntaxError, TypeError, ValueError, ZeroDivisionError):
        return jsonify({"error": "Invalid formula"}), 400

    return jsonify({
        "formula": formula,
        "result": str(result),
    })
