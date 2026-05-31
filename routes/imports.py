"""Data import routes.

Provides ingestion endpoints used by partner integrations to push
inventory, order, and metrics data into the platform.
"""
import os

from flask import Blueprint, current_app, jsonify, request
from lxml import etree

from models.security import (
    SecurityValidationError,
    parse_base64_json,
    safe_eval_expression,
    safe_numeric_formula,
)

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

    if "<!DOCTYPE" in xml_data.upper():
        return jsonify({"error": "DOCTYPE declarations are not allowed"}), 400

    parser = etree.XMLParser(resolve_entities=False, dtd_validation=False, no_network=True, huge_tree=False)
    try:
        root = etree.fromstring(xml_data.encode(), parser)
    except etree.XMLSyntaxError as exc:
        return jsonify({"error": f"Invalid XML: {str(exc)}"}), 400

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
    try:
        result = safe_numeric_formula(formula)
    except SecurityValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "formula": formula,
        "result": str(result),
    })


@imports_bp.route("/binary", methods=["POST"])
def import_binary():
    """Import bulk inventory data from warehouse management systems.

    Accepts base64-encoded data bundles from partner WMS integrations.
    Used for high-throughput batch updates of stock levels and pricing.
    """
    data = request.get_json()
    if not data or "payload" not in data:
        return jsonify({"error": "'payload' field required (base64-encoded)"}), 400

    encoded = data["payload"]
    try:
        imported = parse_base64_json(encoded, 5 * 1024 * 1024)
    except SecurityValidationError as exc:
        return jsonify({"error": str(exc)}), 400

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
    from models.database import ORDERS, USERS

    local_context = {
        "orders": list(ORDERS.values()),
        "users": list(USERS.values()),
        "len": len,
        "sum": sum,
        "min": min,
        "max": max,
    }

    try:
        result = safe_eval_expression(formula, local_context)
    except SecurityValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "formula": formula,
        "result": str(result),
    })
