"""Order model and reference generation.

Provides order creation, lookup, and reference ID generation for the
e-commerce platform.
"""
import threading
from datetime import datetime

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
        return f"ORD-{date_prefix}-{sequence:04d}"


def create_order(username, items):
    """Create a new order for the given user."""
    ref = generate_order_ref()
    validated_items = []

    for item in items:
        price = item["price"]
        qty = item["qty"]

        if isinstance(price, bool) or not isinstance(price, (int, float)):
            raise ValueError("item price must be numeric")
        if isinstance(qty, bool) or not isinstance(qty, (int, float)):
            raise ValueError("item qty must be numeric")
        if price <= 0:
            raise ValueError("item price must be greater than zero")
        if qty <= 0:
            raise ValueError("item qty must be greater than zero")

        validated_items.append({**item, "price": price, "qty": qty})

    total = sum(item["price"] * item["qty"] for item in validated_items)

    order = {
        "ref": ref,
        "username": username,
        "items": validated_items,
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
