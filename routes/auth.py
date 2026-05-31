"""Authentication routes — login and token management."""
from flask import Blueprint, jsonify, request

from models.auth import create_token, verify_password

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["POST"])
def login():
    """Authenticate a user and return a JWT."""
    data = request.get_json()
    if not data or "username" not in data or "password" not in data:
        return jsonify({"error": "Username and password required"}), 400

    user = verify_password(data["username"], data["password"])
    if not user:
        return jsonify({"error": "Invalid credentials"}), 401

    token = create_token(user["username"], user["role"])
    return jsonify({"token": token, "username": user["username"], "role": user["role"]})
