"""Product catalog and integration routes.

Manages the product catalog, partner webhook registrations, and
catalog exports for retail integrations.
"""
import ipaddress
import os
import re
import socket
import tempfile
from urllib.parse import urlparse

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

_SAFE_FILENAME_RE = re.compile(r"[A-Za-z0-9_.-]+")


def _is_unsafe_ip(addr):
    """Return True if ``addr`` is on a reserved/private range."""
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_reserved
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_unspecified
    )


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

    Stores the webhook URL and verifies that the URL resolves to a
    public address before completing registration. The webhook is
    stored in ``pending_validation`` state — the actual validation
    callback is performed asynchronously by a worker that pins the
    connection to the validated IP, so we never issue an outbound
    HTTP request to a hostname controlled by the caller from this
    handler.
    """
    data = request.get_json()
    url = data.get("url") if data else None
    if not url:
        return jsonify({"error": "URL required"}), 400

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

    WEBHOOKS[url] = {
        "url": url,
        "registered_by": request.current_user,
        "status": "pending_validation",
    }
    return jsonify({"message": "Webhook registered"}), 201


@products_bp.route("/export", methods=["POST"])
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

    if not isinstance(filename, str) or not _SAFE_FILENAME_RE.fullmatch(filename):
        return jsonify({"error": "Invalid filename"}), 400

    # Generate the export file using Python file I/O. The previous
    # implementation invoked ``/bin/sh`` with a user-controlled
    # filename, which permitted OS command injection.
    safe_name = os.path.basename(filename) or "catalog_export"
    export_path = os.path.join(tempfile.gettempdir(), f"{safe_name}.{fmt}")

    with open(export_path, "w", encoding="utf-8") as fh:
        fh.write("export started\n")

    return jsonify({"message": "Export complete", "path": export_path})
