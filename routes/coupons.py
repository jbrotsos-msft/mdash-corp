"""Coupon and discount routes.

Manages coupon codes, validation, and application to orders.
Supports percentage and fixed-amount discounts with expiration dates.
"""
import threading
from datetime import datetime, timedelta

from flask import Blueprint, jsonify, request

from models.auth import require_auth
from models.database import ORDERS

coupons_bp = Blueprint("coupons", __name__)

_coupon_lock = threading.Lock()

# Process-local coupon cache
COUPONS = {
    "SAVE10": {
        "code": "SAVE10",
        "discount_percent": 10,
        "expires_at": (datetime.utcnow() + timedelta(days=30)).strftime("%Y-%m-%d"),
        "max_uses": 100,
        "current_uses": 0,
    },
    "SAVE20": {
        "code": "SAVE20",
        "discount_percent": 20,
        "expires_at": (datetime.utcnow() + timedelta(days=30)).strftime("%Y-%m-%d"),
        "max_uses": 50,
        "current_uses": 0,
    },
    "SAVE30": {
        "code": "SAVE30",
        "discount_percent": 30,
        "expires_at": (datetime.utcnow() + timedelta(days=7)).strftime("%Y-%m-%d"),
        "max_uses": 20,
        "current_uses": 0,
    },
    "LOYALTY50": {
        "code": "LOYALTY50",
        "discount_percent": 50,
        "expires_at": (datetime.utcnow() - timedelta(days=1)).strftime("%Y-%m-%d"),
        "max_uses": 5,
        "current_uses": 5,
    },
}

# Track applied coupons per order
ORDER_DISCOUNTS = {}


@coupons_bp.route("", methods=["GET"])
def list_coupons():
    """List available coupons (public info only)."""
    public = []
    for c in COUPONS.values():
        public.append({
            "code": c["code"],
            "discount_percent": c["discount_percent"],
            "expires_at": c["expires_at"],
        })
    return jsonify({"coupons": public})


@coupons_bp.route("/apply", methods=["POST"])
@require_auth
def apply_coupon():
    """Apply a coupon code to an order.

    Validates the coupon exists and has not expired. Applies the discount
    to the order total. A given coupon code can be applied at most once
    to a given order; the resulting total may not drop below zero.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    code = data.get("code")
    order_ref = data.get("order_ref")

    if not code or not order_ref:
        return jsonify({"error": "'code' and 'order_ref' required"}), 400

    # All coupon validity and order-mutation work happens inside the
    # lock so that concurrent requests cannot bypass the usage caps or
    # the per-order deduplication check.
    with _coupon_lock:
        coupon = COUPONS.get(code)
        if not coupon:
            return jsonify({"error": "Coupon not found"}), 404

        today = datetime.utcnow().strftime("%Y-%m-%d")
        if coupon["expires_at"] < today:
            return jsonify({"error": "Coupon has expired"}), 400

        if coupon["current_uses"] >= coupon["max_uses"]:
            return jsonify({"error": "Coupon usage limit reached"}), 400

        order = ORDERS.get(order_ref)
        if not order:
            return jsonify({"error": "Order not found"}), 404

        # Per-order ownership check: only the order owner can apply a
        # coupon to that order. Admins may apply coupons to any order.
        if (
            order.get("username") != request.current_user
            and getattr(request, "current_role", None) != "admin"
        ):
            return jsonify({"error": "Forbidden"}), 403

        applied = ORDER_DISCOUNTS.setdefault(order_ref, [])
        if any(item["code"] == code for item in applied):
            return jsonify({"error": "Coupon already applied to this order"}), 409

        # Apply the discount to the current order total, never below zero.
        discount_amount = round(order["total"] * (coupon["discount_percent"] / 100), 2)
        new_total = round(max(0.0, order["total"] - discount_amount), 2)
        # If clamping to zero would have credited the order, cap the
        # discount at the remaining total so accounting stays balanced.
        discount_amount = round(order["total"] - new_total, 2)
        order["total"] = new_total

        applied.append({
            "code": code,
            "discount_percent": coupon["discount_percent"],
            "discount_amount": discount_amount,
        })

        coupon["current_uses"] += 1

        coupons_applied_snapshot = list(applied)

    return jsonify({
        "message": f"Coupon {code} applied",
        "discount_amount": discount_amount,
        "new_total": order["total"],
        "coupons_applied": coupons_applied_snapshot,
    })


@coupons_bp.route("/validate", methods=["POST"])
def validate_coupon():
    """Check if a coupon code is valid without applying it."""
    data = request.get_json()
    code = data.get("code") if data else None
    if not code:
        return jsonify({"error": "Coupon code required"}), 400

    coupon = COUPONS.get(code)
    if not coupon:
        return jsonify({"error": "Coupon not found"}), 404

    today = datetime.utcnow().strftime("%Y-%m-%d")
    if coupon["expires_at"] < today:
        return jsonify({"error": "Coupon has expired", "code": code}), 400

    if coupon["current_uses"] >= coupon["max_uses"]:
        return jsonify({"error": "Coupon usage limit reached", "code": code}), 400

    with _coupon_lock:
        return jsonify({
            "valid": True,
            "code": code,
            "discount_percent": coupon["discount_percent"],
        })
