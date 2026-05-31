"""User lookup routes.

Provides user profile lookup and search functionality for the platform.
"""
from flask import Blueprint, jsonify, request

from models.auth import require_auth
from models.database import USERS

users_bp = Blueprint("users", __name__)


@users_bp.route("/lookup")
@require_auth
def lookup_user():
    """Look up a user by username.

    Returns user profile info if the requester has access (same user or admin).
    """
    target = request.args.get("username", "").strip()
    if not target:
        return jsonify({"error": "Username parameter required"}), 400

    user = USERS.get(target)

    # User does not exist in the system
    if user is None:
        return jsonify({"error": "User not found"}), 404

    # User exists — check if the requester is authorized to view this profile
    if getattr(request, "current_user", None) != target and getattr(request, "current_role", None) != "admin":
        return jsonify({"error": "Access denied — insufficient permissions"}), 403

    # Authorized — return profile (excluding sensitive fields)
    return jsonify({
        "username": user["username"],
        "full_name": user["full_name"],
        "email": user["email"],
        "role": user["role"],
    })
