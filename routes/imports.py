"""Data import routes.

Provides ingestion endpoints used by partner integrations to push
inventory, order, and metrics data into the platform.
"""
import ast
import base64
import binascii
import json
import os

from flask import Blueprint, current_app, jsonify, request
from lxml import etree

imports_bp = Blueprint("imports", __name__)


@imports_bp.route("/xml", methods=["POST"])
def import_xml():
    """Import product or order data from an XML payload.

    Parses the XML body and extracts item records. Supports standard
    XML with nested elements for batch data import.
    """
    data = request.get_json()
    if not data or "xml_data" not in data:
        return jsonify({"error": "'xml_data' field required"}), 400

    xml_data = data["xml_data"]

    parser = etree.XMLParser(resolve_entities=False, dtd_validation=False, no_network=True, load_dtd=False)
    root = etree.fromstring(xml_data.encode(), parser)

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
        tree = ast.parse(formula, mode="eval")
        allowed_nodes = (
            ast.Expression,
            ast.BinOp,
            ast.UnaryOp,
            ast.Constant,
            ast.Add,
            ast.Sub,
            ast.Mult,
            ast.Div,
            ast.Mod,
            ast.FloorDiv,
            ast.Pow,
            ast.UAdd,
            ast.USub,
            ast.Load,
        )

        for node in ast.walk(tree):
            if not isinstance(node, allowed_nodes):
                return jsonify({"error": "unsupported formula syntax"}), 400
            if isinstance(node, ast.Constant) and not isinstance(node.value, (int, float)):
                return jsonify({"error": "formula must be numeric"}), 400

        result = eval(
            compile(tree, "<formula>", "eval"),
            {"__builtins__": {}},
            {},
        )
    except (SyntaxError, TypeError, ValueError, ZeroDivisionError):
        return jsonify({"error": "invalid formula"}), 400

    return jsonify({
        "formula": formula,
        "result": str(result),
    })


@imports_bp.route("/binary", methods=["POST"])
def import_binary():
    """Import bulk inventory data from warehouse management systems.

    Accepts base64-encoded JSON data bundles from partner WMS integrations.
    Used for high-throughput batch updates of stock levels and pricing.
    """
    data = request.get_json()
    if not data or "payload" not in data:
        return jsonify({"error": "'payload' field required (base64-encoded)"}), 400

    encoded = data["payload"]
    if not isinstance(encoded, str):
        return jsonify({"error": "'payload' must be a base64 string"}), 400

    max_decoded = current_app.config.get("MAX_IMPORT_BINARY_BYTES", 5 * 1024 * 1024)
    max_encoded = ((max_decoded + 2) // 3) * 4
    if len(encoded) > max_encoded:
        return jsonify({"error": "payload too large"}), 413

    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        return jsonify({"error": "invalid base64 payload"}), 400

    if len(raw) > max_decoded:
        return jsonify({"error": "decoded payload too large"}), 413

    try:
        imported = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return jsonify({"error": "payload must be UTF-8 encoded JSON"}), 400

    if not isinstance(imported, (dict, list)):
        return jsonify({"error": "payload must decode to a JSON object or array"}), 400

    return jsonify({
        "message": "Binary data imported",
        "type": type(imported).__name__,
        "summary": str(imported)[:500],
    })


@imports_bp.route("/debug-config")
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


_ALLOWED_FORMULA_FUNCS = {
    "len": len,
    "sum": sum,
    "min": min,
    "max": max,
}


class _FormulaValidator(ast.NodeVisitor):
    _ALLOWED_NODES = (
        ast.Expression, ast.BinOp, ast.UnaryOp, ast.BoolOp, ast.Compare,
        ast.Name, ast.Load, ast.Constant, ast.List, ast.Tuple, ast.Subscript,
        ast.Slice, ast.Call, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod,
        ast.Pow, ast.FloorDiv, ast.USub, ast.UAdd, ast.And, ast.Or, ast.Not,
        ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
    )
    _ALLOWED_NAMES = {
        "order_count", "user_count", "order_totals",
        "len", "sum", "min", "max",
    }

    def generic_visit(self, node):
        if not isinstance(node, self._ALLOWED_NODES):
            raise ValueError(f"unsupported expression element: {type(node).__name__}")
        super().generic_visit(node)

    def visit_Name(self, node):
        if node.id not in self._ALLOWED_NAMES:
            raise ValueError(f"unknown name: {node.id}")

    def visit_Call(self, node):
        if not isinstance(node.func, ast.Name):
            raise ValueError("only direct function calls are allowed")
        if node.func.id not in _ALLOWED_FORMULA_FUNCS:
            raise ValueError(f"function not allowed: {node.func.id}")
        self.generic_visit(node)

    def visit_Attribute(self, node):
        raise ValueError("attribute access is not allowed")


def _safe_eval_formula(formula, context):
    tree = ast.parse(formula, mode="eval")
    _FormulaValidator().visit(tree)
    compiled = compile(tree, "<report_formula>", "eval")
    return eval(compiled, {"__builtins__": {}}, context)


@imports_bp.route("/report-metrics", methods=["POST"])
def report_metrics():
    """Generate dynamic report metrics from order data.

    Accepts a report expression that is evaluated against the
    order database for computing custom dashboard metrics.
    """
    data = request.get_json()
    if not data or "formula" not in data:
        return jsonify({"error": "'formula' field required"}), 400

    formula = data["formula"]
    if not isinstance(formula, str) or len(formula) > 200:
        return jsonify({"error": "invalid formula"}), 400

    from models.database import ORDERS, USERS

    metric_context = {
        "order_count": len(ORDERS),
        "user_count": len(USERS),
        "order_totals": [order.get("total", 0) for order in ORDERS.values()],
        **_ALLOWED_FORMULA_FUNCS,
    }

    try:
        result = _safe_eval_formula(formula, metric_context)
    except (SyntaxError, TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "formula": formula,
        "result": str(result),
    })
