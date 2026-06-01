"""Report generation routes.

Provides report templates, custom report rendering, and data export
endpoints used by the reporting dashboard and external BI integrations.
"""
import json
import re
from datetime import datetime
from urllib.parse import quote

import yaml
from flask import Blueprint, jsonify, make_response, request

from models.auth import require_auth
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

# Reject any format-string placeholder that uses attribute access (``.``),
# subscript access (``[]``), positional indexing, or implicit numbering.
# Only ``{name}`` and ``{name:format_spec}`` with a bare identifier are
# permitted, which prevents traversal into Python object internals via the
# ``str.format`` machinery (e.g. ``{x.__class__.__init__.__globals__}``).
_FORMAT_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
_SAFE_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?::[^{}]*)?$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _validate_format_string(fmt):
    """Return True only if every placeholder in ``fmt`` is a bare name."""
    if not isinstance(fmt, str):
        return False
    for match in _FORMAT_PLACEHOLDER_RE.finditer(fmt):
        body = match.group(1)
        if not _SAFE_FIELD_RE.match(body):
            return False
    return True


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

    if not _validate_format_string(report_layout):
        return jsonify({
            "error": "Layout placeholders must be bare names (e.g. {total_orders})",
        }), 400

    # Build context with order summary data. Object references such as
    # ``ORDERS`` and ``USERS`` are intentionally excluded so that even
    # if a placeholder slips through, it cannot pivot into Python
    # internals via attribute access.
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

    try:
        rendered = report_layout.format_map(context)
    except (KeyError, AttributeError, IndexError) as e:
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
    Non-admin callers receive only their own orders.
    """
    filename = request.args.get("filename", "report")
    fmt = request.args.get("format", "json")

    if fmt not in ("json", "csv"):
        return jsonify({"error": "Format must be 'json' or 'csv'"}), 400

    if not _SAFE_FILENAME_RE.match(filename or ""):
        return jsonify({"error": "Invalid filename"}), 400

    # Filter to the caller's own orders unless they are an admin.
    if getattr(request, "current_role", None) == "admin":
        orders_list = list(ORDERS.values())
    else:
        orders_list = [
            o for o in ORDERS.values()
            if o.get("username") == request.current_user
        ]

    if fmt == "json":
        content = json.dumps(orders_list, indent=2, default=str)
        content_type = "application/json"
    else:
        lines = ["ref,username,total,status,created_at"]
        for o in orders_list:
            lines.append(f"{o['ref']},{o['username']},{o['total']},{o['status']},{o['created_at']}")
        content = "\n".join(lines)
        content_type = "text/csv"

    response = make_response(content)
    response.headers["Content-Type"] = content_type

    safe_filename = quote(f"{filename}.{fmt}")
    response.headers["Content-Disposition"] = f'attachment; filename="{safe_filename}"'

    report_title = request.args.get("title", "Order Report")
    response.headers["X-Report-Title"] = report_title.replace("\r", "").replace("\n", "")

    return response


@reports_bp.route("/template-config", methods=["POST"])
@require_auth
def configure_template():
    """Configure a report template from structured input.

    Accepts a configuration payload defining template properties
    (name, format_string, fields, styling). The parsed config
    is stored as a new report template for the BI dashboard.
    Only admins may add or replace templates.
    """
    if getattr(request, "current_role", None) != "admin":
        return jsonify({"error": "Admin role required"}), 403

    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    yaml_config = data.get("yaml_config")
    template_id = data.get("template_id")

    if not yaml_config or not template_id:
        return jsonify({"error": "'yaml_config' and 'template_id' required"}), 400

    try:
        # ``safe_load`` rejects arbitrary tag handlers and Python object
        # instantiation, which the previous ``unsafe_load`` permitted.
        config = yaml.safe_load(yaml_config)
    except yaml.YAMLError as e:
        return jsonify({"error": f"Invalid YAML: {str(e)}"}), 400

    if not isinstance(config, dict):
        return jsonify({"error": "YAML must parse to a dictionary"}), 400

    required = ["name", "format_string"]
    for field in required:
        if field not in config:
            return jsonify({"error": f"Missing required field: {field}"}), 400

    if not _validate_format_string(config["format_string"]):
        return jsonify({
            "error": "format_string placeholders must be bare names",
        }), 400

    REPORT_TEMPLATES[template_id] = config

    return jsonify({
        "message": "Template configured",
        "template_id": template_id,
        "template": config,
    }), 201
