"""Report generation routes.

Provides report templates, custom report rendering, and data export
endpoints used by the reporting dashboard and external BI integrations.
"""
import csv
import json
from datetime import datetime
from io import StringIO

import yaml
from flask import Blueprint, jsonify, make_response, request
from werkzeug.utils import secure_filename

from models.auth import require_admin, require_auth
from models.database import ORDERS, USERS
from security_helpers import safe_header_value, safe_template

reports_bp = Blueprint("reports", __name__)


# Report template store
REPORT_TEMPLATES = {
    "sales_summary": {
        "name": "Sales Summary",
        "format_string": "Sales Report for ${period}: Total orders: ${order_count}, Revenue: $${revenue}",
        "fields": ["period", "order_count", "revenue"],
    },
    "user_activity": {
        "name": "User Activity",
        "format_string": "User ${username} — Orders: ${order_count}, Last active: ${last_active}",
        "fields": ["username", "order_count", "last_active"],
    },
}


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
        rendered = safe_template(template["format_string"], values)
    except ValueError as e:
        return jsonify({"error": f"Template error: {str(e)}"}), 400

    return jsonify({
        "report": rendered,
        "template": template_name,
        "generated_at": datetime.utcnow().isoformat(),
    })


@reports_bp.route("/custom", methods=["POST"])
@require_auth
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

    # Build context with order summary data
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

    # Render the report with current order and user data as context
    try:
        rendered = safe_template(report_layout, context)
    except ValueError as e:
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
    filename = secure_filename(request.args.get("filename", "report")) or "report"
    fmt = request.args.get("format", "json")

    if fmt not in ("json", "csv"):
        return jsonify({"error": "Format must be 'json' or 'csv'"}), 400

    # Build report data
    orders_list = list(ORDERS.values())

    if fmt == "json":
        content = json.dumps(orders_list, indent=2, default=str)
        content_type = "application/json"
    else:
        output = StringIO()
        writer = csv.writer(output)
        writer.writerow(["ref", "username", "total", "status", "created_at"])
        for o in orders_list:
            writer.writerow([o["ref"], o["username"], o["total"], o["status"], o["created_at"]])
        content = output.getvalue()
        content_type = "text/csv"

    response = make_response(content)
    response.headers["Content-Type"] = content_type

    # Filename placed directly into the Content-Disposition header
    response.headers["Content-Disposition"] = f'attachment; filename="{filename}.{fmt}"'

    report_title = safe_header_value(request.args.get("title", "Order Report"), "Order Report")
    response.headers["X-Report-Title"] = report_title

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

    if template_id in REPORT_TEMPLATES:
        return jsonify({"error": "Built-in templates cannot be overwritten"}), 400

    REPORT_TEMPLATES[template_id] = {
        "name": str(config["name"]),
        "format_string": str(config["format_string"]),
        "fields": config.get("fields", []),
    }

    return jsonify({
        "message": "Template configured",
        "template_id": template_id,
        "template": config,
    }), 201
