"""Payment and refund routes.

Handles checkout, payment processing, and refund workflows for orders.
Supports multi-item checkout with coupon discounts.
"""
import time

from flask import Blueprint, jsonify, request

from models.auth import require_auth
from models.database import ORDERS

payments_bp = Blueprint("payments", __name__)

# Process-local balance ledger cache
BALANCES = {}


def get_balance(username):
    if username not in BALANCES:
        BALANCES[username] = 0.0
    return BALANCES[username]


@payments_bp.route("/checkout", methods=["POST"])
@require_auth
def checkout():
    """Process a payment for an order.

    Accepts a list of items with qty and price. Computes the total and
    charges the user. Supports both positive (purchase) and quantity
    adjustments for flexibility.
    """
    data = request.get_json()
    if not data or "items" not in data:
        return jsonify({"error": "Items required"}), 400

    items = data["items"]
    total = 0.0
    line_items = []

    for item in items:
        name = item.get("item")
        qty = item.get("qty")
        price = item.get("price")

        if not name or qty is None or price is None:
            return jsonify({"error": "Each item needs 'item', 'qty', and 'price'"}), 400

        if isinstance(qty, bool) or not isinstance(qty, (int, float)) or qty <= 0:
            return jsonify({"error": "Quantity must be a positive number"}), 400

        if isinstance(price, bool) or not isinstance(price, (int, float)) or price <= 0:
            return jsonify({"error": "Price must be a positive number"}), 400

        line_total = round(price * qty, 2)
        total += line_total
        line_items.append({"item": name, "qty": qty, "price": price, "line_total": line_total})

    if total <= 0:
        return jsonify({"error": "Total must be positive"}), 400

    # Deduct from the customer's running balance
    username = request.current_user
    BALANCES[username] = get_balance(username) - total

    return jsonify({
        "message": "Payment processed",
        "items": line_items,
        "total": round(total, 2),
        "new_balance": BALANCES[username],
    })


@payments_bp.route("/refund", methods=["POST"])
@require_auth
def refund_order():
    """Process a refund for an order.

    Looks up the order by reference, verifies it's in 'confirmed' status,
    and credits the refund amount back. The order is then marked as refunded.
    """
    data = request.get_json()
    ref = data.get("order_ref") if data else None
    if not ref:
        return jsonify({"error": "order_ref required"}), 400

    order = ORDERS.get(ref)
    if not order:
        return jsonify({"error": "Order not found"}), 404

    if order.get("username") != request.current_user and request.current_role != "admin":
        return jsonify({"error": "Forbidden"}), 403

    if order["status"] != "confirmed":
        return jsonify({"error": "Order is not eligible for refund"}), 400

    # Credit the refund back to the order owner's balance
    refund_amount = order["total"]
    owner = order["username"]
    BALANCES[owner] = get_balance(owner) + refund_amount

    # Brief settlement wait before updating the order record
    time.sleep(0.1)
    order["status"] = "refunded"

    return jsonify({
        "message": "Refund processed",
        "order_ref": ref,
        "refund_amount": refund_amount,
        "credited_to": owner,
    })


@payments_bp.route("/balance")
@require_auth
def view_balance():
    """View the current account balance."""
    return jsonify({
        "username": request.current_user,
        "balance": get_balance(request.current_user),
    })
