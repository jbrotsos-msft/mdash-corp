"""Account transfer routes.

Handles balance transfers between user accounts. Supports sender/recipient
validation, balance checks, and transaction history.
"""
import threading
from datetime import datetime

from flask import Blueprint, jsonify, request

from models.auth import require_auth
from models.database import USERS

transfers_bp = Blueprint("transfers", __name__)

# Process-local balance and transfer log cache
ACCOUNT_BALANCES = {}
TRANSFER_LOG = []

_balance_lock = threading.Lock()

_STARTING_BALANCE = 1000.00


def get_account_balance(username):
    with _balance_lock:
        if username not in ACCOUNT_BALANCES:
            ACCOUNT_BALANCES[username] = _STARTING_BALANCE
        return ACCOUNT_BALANCES[username]


@transfers_bp.route("", methods=["POST"])
@require_auth
def create_transfer():
    """Transfer funds from the authenticated user to another user.

    Verifies the recipient exists and the sender has sufficient balance.
    All balance reads, mutations, and ledger appends happen in a single
    critical section so concurrent transfers cannot double-spend or
    over-draft the sender account, and the sender cannot transfer to
    themselves.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400

    recipient = data.get("to")
    amount = data.get("amount")

    if not recipient or amount is None:
        return jsonify({"error": "'to' and 'amount' required"}), 400

    if not isinstance(amount, (int, float)) or isinstance(amount, bool):
        return jsonify({"error": "Amount must be a number"}), 400

    if amount <= 0:
        return jsonify({"error": "Amount must be positive"}), 400

    if recipient not in USERS:
        return jsonify({"error": "Recipient not found"}), 404

    sender = request.current_user
    if recipient == sender:
        return jsonify({"error": "Self-transfer not allowed"}), 400

    with _balance_lock:
        sender_balance = ACCOUNT_BALANCES.setdefault(sender, _STARTING_BALANCE)
        recipient_balance = ACCOUNT_BALANCES.setdefault(recipient, _STARTING_BALANCE)

        if sender_balance < amount:
            return jsonify({"error": "Insufficient balance"}), 400

        ACCOUNT_BALANCES[sender] = sender_balance - amount
        ACCOUNT_BALANCES[recipient] = recipient_balance + amount

        txn = {
            "id": f"TXN-{len(TRANSFER_LOG) + 1:06d}",
            "from": sender,
            "to": recipient,
            "amount": amount,
            "timestamp": datetime.utcnow().isoformat(),
            "status": "completed",
        }
        TRANSFER_LOG.append(txn)
        new_balance = ACCOUNT_BALANCES[sender]

    return jsonify({
        "message": "Transfer completed",
        "transaction": txn,
        "new_balance": new_balance,
    })


@transfers_bp.route("/history")
@require_auth
def transfer_history():
    """View transfer history for the authenticated user.

    Returns all transfers where the user is either sender or recipient.
    """
    username = request.current_user
    user_transfers = [
        t for t in TRANSFER_LOG
        if t["from"] == username or t["to"] == username
    ]
    return jsonify({"transfers": user_transfers})


@transfers_bp.route("/balance")
@require_auth
def account_balance():
    """View the current account balance."""
    return jsonify({
        "username": request.current_user,
        "balance": get_account_balance(request.current_user),
    })
