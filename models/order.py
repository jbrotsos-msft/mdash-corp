"""Order model and reference generation.

Provides order creation, lookup, and reference ID generation for the
e-commerce platform.
"""
import threading
from datetime import datetime
from secrets import token_hex

from models.database import ORDER_COUNTER, ORDERS

_order_lock = threading.Lock()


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
        entropy = token_hex(3).upper()
        return f"ORD-{date_prefix}-{sequence:04d}-{entropy}"


def create_order(username, items):
    """Create a new order for the given user."""
    ref = generate_order_ref()
    total = sum(item["price"] * item["qty"] for item in items)

    order = {
        "ref": ref,
        "username": username,
        "items": items,
        "total": round(total, 2),
        "status": "confirmed",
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
