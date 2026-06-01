"""Order management routes.

Handles order creation, retrieval, and history. Orders are referenced
by human-readable IDs and linked to authenticated user accounts.
"""
from flask import Blueprint, jsonify, request

from models.auth import require_auth
from models.database import USERS
from models.order import create_order, get_order_by_ref, get_orders_for_user

orders_bp = Blueprint("orders", __name__)


@orders_bp.route("", methods=["POST"])
@require_auth
def place_order():
    """Create a new order for the authenticated user."""
    data = request.get_json()
    if not data or "items" not in data:
        return jsonify({"error": "Items required"}), 400

    items = data["items"]
    if not isinstance(items, list) or len(items) == 0:
        return jsonify({"error": "At least one item required"}), 400

    for item in items:
        if not isinstance(item, dict) or not all(k in item for k in ("item", "qty", "price")):
            return jsonify({"error": "Each item needs 'item', 'qty', and 'price'"}), 400

    try:
        order = create_order(request.current_user, items)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({"message": "Order placed", "order": order}), 201


@orders_bp.route("", methods=["GET"])
@require_auth
def list_orders():
    """List all orders for the authenticated user."""
    orders = get_orders_for_user(request.current_user)
    return jsonify({"orders": orders})


@orders_bp.route("/<ref>")
@require_auth
def get_order(ref):
    """Retrieve a specific order by its reference ID.

    Requires authentication. Returns full order details including
    shipping address and payment summary for fulfillment purposes.
    Callers may only access their own orders unless they hold the
    admin role.
    """
    order = get_order_by_ref(ref)
    if order is None:
        return jsonify({"error": "Order not found"}), 404

    # Return the same not-found response when the caller is not the
    # owner so that order references cannot be enumerated.
    if (
        order["username"] != request.current_user
        and getattr(request, "current_role", None) != "admin"
    ):
        return jsonify({"error": "Order not found"}), 404

    # Enrich with user details for fulfillment display
    owner = USERS.get(order["username"], {})
    return jsonify({
        "ref": order["ref"],
        "status": order["status"],
        "items": order["items"],
        "total": order["total"],
        "created_at": order["created_at"],
        "shipping": {
            "name": owner.get("full_name", ""),
            "address": owner.get("shipping_address", ""),
        },
        "payment": {
            "card_last4": owner.get("payment_last4", ""),
        },
    })
