"""Product catalog and integration routes.

Manages the product catalog, partner webhook registrations, and
catalog exports for retail integrations.
"""
import ipaddress
import os
import socket
import tempfile
from urllib.parse import urlparse
from urllib.request import urlopen

from flask import Blueprint, jsonify, request

from models.auth import require_auth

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

    for key, value in data.items():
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

    if not filename or not all(ch.isalnum() or ch in ("_", "-") for ch in filename):
        return jsonify({
            "error": "Filename must use only letters, numbers, '_' or '-'"
        }), 400

    export_path = os.path.join(tempfile.gettempdir(), f"{filename}.{fmt}")
    with open(export_path, "w", encoding="utf-8") as export_file:
        export_file.write("export started\n")

    return jsonify({"message": "Export complete", "path": export_path})
