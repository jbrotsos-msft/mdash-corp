"""Payment and refund routes.

Handles checkout, payment processing, and refund workflows for orders.
Supports multi-item checkout with coupon discounts.
"""
import secrets
import threading
from datetime import datetime

from flask import Blueprint, jsonify, request

from models.auth import require_auth
from models.database import ORDERS

payments_bp = Blueprint("payments", __name__)

# Process-local balance ledger cache
BALANCES = {}

_balance_lock = threading.Lock()
_refund_lock = threading.Lock()


def get_balance(username):
    if username not in BALANCES:
        BALANCES[username] = 0.0
    return BALANCES[username]


@payments_bp.route("/checkout", methods=["POST"])
@require_auth
def checkout():
    """Process a payment for an order.

    Accepts a list of items with qty and price. Computes the total and
    charges the user. Each item must have a strictly positive qty and
    price, and the resulting total must be greater than zero.
    """
    data = request.get_json()
    if not data or "items" not in data:
        return jsonify({"error": "Items required"}), 400

    items = data["items"]
    if not isinstance(items, list) or not items:
        return jsonify({"error": "Items must be a non-empty list"}), 400

    total = 0.0
    line_items = []

    for item in items:
        if not isinstance(item, dict):
            return jsonify({"error": "Each item must be an object"}), 400

        name = item.get("item")
        qty = item.get("qty")
        price = item.get("price")

        if not name or qty is None or price is None:
            return jsonify({"error": "Each item needs 'item', 'qty', and 'price'"}), 400

        if (
            not isinstance(qty, (int, float))
            or isinstance(qty, bool)
            or not isinstance(price, (int, float))
            or isinstance(price, bool)
        ):
            return jsonify({"error": "Quantity and price must be numbers"}), 400

        if qty <= 0 or price <= 0:
            return jsonify({"error": "Quantity and price must be greater than zero"}), 400

        line_total = round(price * qty, 2)
        total += line_total
        line_items.append({"item": name, "qty": qty, "price": price, "line_total": line_total})

    if total <= 0:
        return jsonify({"error": "Total must be greater than zero"}), 400

    # Deduct from the customer's running balance and mark any
    # referenced order as paid in one critical section.
    username = request.current_user
    order_ref = data.get("order_ref")
    with _balance_lock:
        BALANCES[username] = get_balance(username) - total

        if order_ref:
            order = ORDERS.get(order_ref)
            if order and order.get("username") == username and not order.get("paid"):
                order["paid"] = True
                order["status"] = "paid"
                order["payment_id"] = f"PAY-{secrets.token_hex(8)}"
                order["paid_at"] = datetime.utcnow().isoformat()

        new_balance = BALANCES[username]

    return jsonify({
        "message": "Payment processed",
        "items": line_items,
        "total": round(total, 2),
        "new_balance": new_balance,
    })


@payments_bp.route("/refund", methods=["POST"])
@require_auth
def refund_order():
    """Process a refund for an order.

    Looks up the order by reference, verifies the caller is the owner
    (or an admin), verifies the order is in the ``paid`` state and has
    a recorded payment, credits the refund amount back, and marks the
    order ``refunded``. The whole sequence runs in one critical section
    so a double-spend cannot occur via concurrent refund requests.
    """
    data = request.get_json()
    ref = data.get("order_ref") if data else None
    if not ref:
        return jsonify({"error": "order_ref required"}), 400

    with _refund_lock:
        order = ORDERS.get(ref)
        if not order:
            return jsonify({"error": "Order not found"}), 404

        if (
            order["username"] != request.current_user
            and getattr(request, "current_role", None) != "admin"
        ):
            return jsonify({"error": "Forbidden"}), 403

        if order.get("status") != "paid" or not order.get("paid") or not order.get("payment_id"):
            return jsonify({"error": "Order is not eligible for refund"}), 400

        refund_amount = order["total"]
        owner = order["username"]
        BALANCES[owner] = get_balance(owner) + refund_amount
        order["status"] = "refunded"
        order["paid"] = False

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
