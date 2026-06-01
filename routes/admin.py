"""Admin routes — role management.

Provides administrative endpoints for managing user roles and permissions.
Restricted to admin-level accounts via role-based access control.
"""
import threading

from flask import Blueprint, jsonify, request

from models.auth import require_admin, require_auth
from models.database import USERS

admin_bp = Blueprint("admin", __name__)

# Process-local role change requests
ROLE_REQUESTS = {}

_role_request_lock = threading.Lock()


@admin_bp.route("/role-request", methods=["POST"])
@require_auth
def create_role_request():
    """Create a role change request for review."""
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400
    username = data.get("username")
    new_role = data.get("new_role")

    if not username or not new_role:
        return jsonify({"error": "Username and new_role required"}), 400

    if username not in USERS:
        return jsonify({"error": "User not found"}), 404

    if new_role not in ("customer", "admin", "support"):
        return jsonify({"error": "Invalid role"}), 400

    # Users may only request role changes for themselves; admins may
    # request changes for any user (the four-eyes approval still applies).
    if username != request.current_user and request.current_role != "admin":
        return jsonify({
            "error": "Users may only create role requests for themselves",
        }), 403

    with _role_request_lock:
        existing_request = ROLE_REQUESTS.get(username)
        if existing_request is not None and existing_request.get("approval_status") in (
            "pending",
            "approved",
        ):
            return jsonify({
                "error": "Role request already exists for this user",
                "current_status": existing_request.get("approval_status"),
            }), 409

        ROLE_REQUESTS[username] = {
            "username": username,
            "current_role": USERS[username]["role"],
            "requested_role": new_role,
            "requested_by": request.current_user,
            "approval_status": "pending",
        }
        return jsonify({"message": "Role change request created", "request": ROLE_REQUESTS[username]}), 201


@admin_bp.route("/role-request/<username>/approve", methods=["POST"])
@require_admin
def approve_role_request(username):
    """Approve a pending role change request.

    Only admins can approve. Approval must precede applying the role change
    via /role to enforce a two-step review workflow. The approving admin
    must be different from the requester to enforce separation of duties.
    """
    with _role_request_lock:
        role_request = ROLE_REQUESTS.get(username)
        if role_request is None:
            return jsonify({"error": "No role change request found for this user"}), 404

        if role_request.get("approval_status") != "pending":
            return jsonify({
                "error": "Role request is not in pending state",
                "current_status": role_request.get("approval_status"),
            }), 400

        # Four-eyes separation of duties: the approver must not be the
        # principal who created the request.
        if role_request.get("requested_by") == request.current_user:
            return jsonify({
                "error": "Approver must be different from the requester",
            }), 403

        role_request["approval_status"] = "approved"
        role_request["approved_by"] = request.current_user
        return jsonify({"message": "Role request approved", "request": role_request})


@admin_bp.route("/role", methods=["POST"])
@require_admin
def change_role():
    """Apply a role change for a user.

    Requires that a role change request exists for the target user.
    The admin applying the change must have admin privileges.
    """
    data = request.get_json()
    if not data:
        return jsonify({"error": "Request body required"}), 400
    username = data.get("username")
    new_role = data.get("new_role")

    if not username or not new_role:
        return jsonify({"error": "Username and new_role required"}), 400

    if username not in USERS:
        return jsonify({"error": "User not found"}), 404

    with _role_request_lock:
        # Verify a role change request exists for this user
        role_request = ROLE_REQUESTS.get(username)
        if role_request is None:
            return jsonify({"error": "No role change request found for this user"}), 400

        # Verify the requested role matches
        if role_request["requested_role"] != new_role:
            return jsonify({"error": "Role does not match the pending request"}), 400

        # Apply the role change only after explicit approval is recorded
        if role_request.get("approval_status") != "approved":
            return jsonify({
                "error": "Role change request has not been approved",
                "current_status": role_request.get("approval_status", "pending"),
            }), 403

        # Flip the request to "applied" inside the lock so that a
        # concurrent /role call cannot use the same approval twice.
        role_request["approval_status"] = "applied"
        USERS[username]["role"] = new_role

        return jsonify({
            "message": f"Role updated for {username}",
            "old_role": role_request["current_role"],
            "new_role": new_role,
        })
