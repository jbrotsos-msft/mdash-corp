"""Report generation routes.

Provides report templates, custom report rendering, and data export
endpoints used by the reporting dashboard and external BI integrations.
"""
import json
import re
from datetime import datetime
from string import Formatter

import yaml
from flask import Blueprint, jsonify, make_response, request

from models.auth import require_admin, require_auth
from models.database import ORDERS, USERS

reports_bp = Blueprint("reports", __name__)


# Report template store
REPORT_TEMPLATES = {
    "sales_summary": {
        "name": "Sales Summary",
        "format_string": "Sales Report for {period}: Total orders: {order_count}, Revenue: ${revenue:.2f}",
        "fields": ["period", "order_count", "revenue"],
    },
    "user_activity": {
        "name": "User Activity",
        "format_string": "User {username} — Orders: {order_count}, Last active: {last_active}",
        "fields": ["username", "order_count", "last_active"],
    },
}


RESERVED_TEMPLATE_IDS = frozenset(REPORT_TEMPLATES.keys())


@reports_bp.route("/generate", methods=["POST"])
@require_auth
def generate_report():
    """Generate a report from a named template with provided data.

    Accepts a template name and data values. The template's format string
    is populated with the provided values and returned.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    template_name = data.get("template")
    values = data.get("values", {})

    if not template_name:
        return jsonify({"error": "'template' name required"}), 400

    template = REPORT_TEMPLATES.get(template_name)
    if not template:
        return jsonify({"error": "Template not found"}), 404

    try:
        rendered = template["format_string"].format_map(values)
    except (KeyError, IndexError) as e:
        return jsonify({"error": f"Missing template variable: {str(e)}"}), 400

    return jsonify({
        "report": rendered,
        "template": template_name,
        "generated_at": datetime.utcnow().isoformat(),
    })


@reports_bp.route("/custom", methods=["POST"])
def custom_report():
    """Generate a custom-formatted report for the BI dashboard.

    Accepts a layout specification and renders it with current
    order and revenue data. Used by the analytics team for
    ad-hoc reporting.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    report_layout = data.get("layout")
    if not report_layout:
        return jsonify({"error": "'layout' required"}), 400

    # Build context with order summary data (no raw USERS/ORDERS objects)
    total_orders = len(ORDERS)
    total_revenue = sum(o.get("total", 0) for o in ORDERS.values())
    user_count = len(USERS)

    context = {
        "total_orders": total_orders,
        "total_revenue": total_revenue,
        "user_count": user_count,
        "generated_at": datetime.utcnow().isoformat(),
        "app_name": "MDASH Store",
    }

    # Validate that format string only references allowed scalar fields
    allowed_fields = set(context.keys())
    formatter = Formatter()
    try:
        for _, field_name, format_spec, conversion in formatter.parse(report_layout):
            if field_name is None:
                continue
            if field_name not in allowed_fields:
                return jsonify({"error": "Unsupported layout field"}), 400
            if format_spec or conversion:
                return jsonify({"error": "Format specifiers are not supported"}), 400
        rendered = report_layout.format_map(context)
    except (KeyError, AttributeError, IndexError, ValueError) as e:
        return jsonify({"error": f"Format error: {str(e)}"}), 400

    return jsonify({
        "report": rendered,
        "generated_at": context["generated_at"],
    })


@reports_bp.route("/export")
@require_auth
def export_report():
    """Export order data as a downloadable file.

    Accepts a 'filename' parameter to set the download name and a 'format'
    parameter ('json' or 'csv'). Returns the data with appropriate headers.
    """
    filename = request.args.get("filename", "report")
    fmt = request.args.get("format", "json")

    if fmt not in ("json", "csv"):
        return jsonify({"error": "Format must be 'json' or 'csv'"}), 400

    # Build report data
    orders_list = list(ORDERS.values())

    if fmt == "json":
        content = json.dumps(orders_list, indent=2, default=str)
        content_type = "application/json"
    else:
        lines = ["ref,username,total,status,created_at"]
        for o in orders_list:
            lines.append(f"{o['ref']},{o['username']},{o['total']},{o['status']},{o['created_at']}")
        content = "\n".join(lines)
        content_type = "text/csv"

    # Sanitize header values to prevent CRLF injection
    safe_filename = re.sub(r"[\r\n\"\\]", "", filename)
    safe_title = re.sub(r"[\r\n]", "", request.args.get("title", "Order Report"))

    response = make_response(content)
    response.headers["Content-Type"] = content_type

    response.headers["Content-Disposition"] = f'attachment; filename="{safe_filename}.{fmt}"'
    response.headers["X-Report-Title"] = safe_title

    return response


@reports_bp.route("/template-config", methods=["POST"])
@require_admin
def configure_template():
    """Configure a report template from structured input.

    Accepts a configuration payload defining template properties
    (name, format_string, fields, styling). The parsed config
    is stored as a new report template for the BI dashboard.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    yaml_config = data.get("yaml_config")
    template_id = data.get("template_id")

    if not yaml_config or not template_id:
        return jsonify({"error": "'yaml_config' and 'template_id' required"}), 400

    if not isinstance(template_id, str) or not re.fullmatch(r"[a-z0-9_]{1,64}", template_id):
        return jsonify({"error": "Invalid template_id"}), 400

    if template_id in RESERVED_TEMPLATE_IDS:
        return jsonify({"error": "template_id is reserved"}), 403

    if template_id in REPORT_TEMPLATES:
        return jsonify({"error": "template_id already exists"}), 409

    try:
        config = yaml.safe_load(yaml_config)
    except yaml.YAMLError as e:
        return jsonify({"error": f"Invalid YAML: {str(e)}"}), 400

    if not isinstance(config, dict):
        return jsonify({"error": "YAML must parse to a dictionary"}), 400

    required = ["name", "format_string"]
    for field in required:
        if field not in config:
            return jsonify({"error": f"Missing required field: {field}"}), 400
        if not isinstance(config[field], str):
            return jsonify({"error": f"Field '{field}' must be a string"}), 400

    REPORT_TEMPLATES[template_id] = config

    return jsonify({
        "message": "Template configured",
        "template_id": template_id,
        "template": config,
    }), 201
