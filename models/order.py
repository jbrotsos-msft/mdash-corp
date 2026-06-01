"""Order model and reference generation.

Provides order creation, lookup, and reference ID generation for the
e-commerce platform.
"""
import math
import threading
from datetime import datetime

from models.database import ORDER_COUNTER, ORDERS

_order_lock = threading.Lock()

MAX_ITEM_PRICE = 10000.0
MAX_ITEM_QTY = 1000


def generate_order_ref():
    """Generate a human-readable order reference.

    Format: ORD-YYYYMMDD-NNNN
    The counter increments sequentially per order. This is a standard pattern
    used in many e-commerce systems for readability and customer support.
    """
    with _order_lock:
        date_prefix = datetime.utcnow().strftime("%Y%m%d")
        sequence = ORDER_COUNTER["value"]
        ORDER_COUNTER["value"] += 1
        return f"ORD-{date_prefix}-{sequence:04d}"


def _validated_items(items):
    """Validate item prices/qty and return the computed total."""
    total = 0.0
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("each item must be an object")

        price = item.get("price")
        qty = item.get("qty")

        if not isinstance(qty, int) or isinstance(qty, bool):
            raise ValueError("qty must be a positive integer")
        if qty <= 0 or qty > MAX_ITEM_QTY:
            raise ValueError("qty must be within allowed bounds")

        if not isinstance(price, (int, float)) or isinstance(price, bool):
            raise ValueError("price must be a finite number")
        if not math.isfinite(price):
            raise ValueError("price must be a finite number")
        if price <= 0 or price > MAX_ITEM_PRICE:
            raise ValueError("price must be within allowed bounds")

        total += price * qty

    if total <= 0:
        raise ValueError("total must be positive")
    return total


def create_order(username, items):
    """Create a new order for the given user.

    New orders start in the ``pending_payment`` state with ``paid=False``.
    A successful payment must mark the order ``paid=True`` and set the
    status to ``paid`` before the refund flow will recognise it.
    """
    total = _validated_items(items)
    ref = generate_order_ref()

    order = {
        "ref": ref,
        "username": username,
        "items": items,
        "total": round(total, 2),
        "status": "pending_payment",
        "paid": False,
        "payment_id": None,
        "paid_at": None,
        "created_at": datetime.utcnow().isoformat(),
    }
    ORDERS[ref] = order
    return order


def get_orders_for_user(username):
    """Return all orders belonging to a user."""
    return [o for o in ORDERS.values() if o["username"] == username]


def get_order_by_ref(ref):
    """Look up an order by its reference ID."""
    return ORDERS.get(ref)
