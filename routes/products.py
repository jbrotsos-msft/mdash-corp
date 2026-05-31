"""Product catalog and integration routes.

Manages the product catalog, partner webhook registrations, and
catalog exports for retail integrations.
"""
import tempfile
from urllib.request import urlopen

from flask import Blueprint, jsonify, request

from models.auth import require_admin, require_auth
from models.security import SecurityValidationError, safe_export_path, validate_public_http_url

products_bp = Blueprint("products", __name__)

# Process-local product catalog cache
PRODUCTS = {
    "PROD-001": {
        "id": "PROD-001",
        "name": "Azure Security Book",
        "price": 49.99,
        "cost_price": 12.50,
        "supplier_id": "SUP-100",
        "is_featured": False,
        "stock": 200,
        "category": "books",
    },
    "PROD-002": {
        "id": "PROD-002",
        "name": "YubiKey 5 NFC",
        "price": 45.00,
        "cost_price": 18.00,
        "supplier_id": "SUP-200",
        "is_featured": True,
        "stock": 500,
        "category": "security",
    },
}

# Registered webhooks
WEBHOOKS = {}


@products_bp.route("", methods=["GET"])
def list_products():
    """List all products in the catalog."""
    public_products = []
    for p in PRODUCTS.values():
        public_products.append({
            "id": p["id"],
            "name": p["name"],
            "price": p["price"],
            "stock": p["stock"],
            "category": p["category"],
        })
    return jsonify({"products": public_products})


@products_bp.route("/<product_id>", methods=["PATCH"])
@require_admin
def update_product(product_id):
    """Update a product's public-facing details.

    Accepts a JSON body with the fields to update (name, price,
    stock, category). Used by the catalog management dashboard.
    """
    product = PRODUCTS.get(product_id)
    if not product:
        return jsonify({"error": "Product not found"}), 404

    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    allowed_fields = {"name", "price", "stock", "category", "is_featured"}
    for key, value in data.items():
        if key not in allowed_fields:
            return jsonify({"error": f"Field '{key}' cannot be updated"}), 400
        product[key] = value

    return jsonify({"message": "Product updated", "product": product})


@products_bp.route("/webhook", methods=["POST"])
@require_auth
def register_webhook():
    """Register a partner webhook for inventory change notifications.

    Stores the webhook URL and verifies connectivity before
    completing registration. Partners receive stock-level updates
    when inventory changes.
    """
    data = request.get_json()
    url = data.get("url") if data else None
    if not url:
        return jsonify({"error": "URL required"}), 400

    try:
        validate_public_http_url(url)
    except (SecurityValidationError, OSError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400

    response = urlopen(url, timeout=5)
    status = response.getcode()

    WEBHOOKS[url] = {"url": url, "registered_by": request.current_user, "status": "active"}
    return jsonify({"message": "Webhook registered", "validation_status": status}), 201


@products_bp.route("/export", methods=["POST"])
@require_auth
def export_catalog():
    """Export the product catalog for partner integrations.

    Generates a catalog file in the specified format (csv/json)
    with the given filename for distribution to retail partners.
    """
    data = request.get_json()
    fmt = data.get("format", "csv") if data else "csv"
    filename = data.get("filename", "catalog_export") if data else "catalog_export"

    if fmt not in ("csv", "json"):
        return jsonify({"error": "Format must be 'csv' or 'json'"}), 400

    try:
        export_path = safe_export_path(tempfile.gettempdir(), filename, fmt)
    except SecurityValidationError as exc:
        return jsonify({"error": str(exc)}), 400

    with open(export_path, "w", encoding="utf-8") as handle:
        handle.write("export started\n")

    return jsonify({"message": "Export complete", "path": export_path})
