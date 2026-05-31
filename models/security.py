"""Security-focused helpers shared by route handlers."""
import ast
import base64
import binascii
import csv
import hashlib
import hmac
import ipaddress
import json
import math
import os
import secrets
import socket
import string
from io import StringIO
from urllib.parse import urlparse

from markupsafe import escape
from werkzeug.utils import secure_filename

PBKDF2_ITERATIONS = 260_000
SALT_BYTES = 16
MAX_FORMULA_RESULT = 1_000_000_000


class SecurityValidationError(ValueError):
    """Raised when untrusted input fails a security validation."""


def create_password_record(password: str) -> tuple[str, str]:
    """Return a salted PBKDF2 password hash and its salt."""
    salt = secrets.token_hex(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return digest, salt


def verify_password_record(password: str, expected_hash: str, salt: str) -> bool:
    """Verify a password using constant-time comparison."""
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    ).hex()
    return hmac.compare_digest(digest, expected_hash)


_DUMMY_HASH, _DUMMY_SALT = create_password_record(secrets.token_urlsafe(32))


def verify_password_record_or_dummy(password: str, expected_hash: str | None, salt: str | None) -> bool:
    """Run password verification even for missing users to reduce timing leaks."""
    return verify_password_record(password, expected_hash or _DUMMY_HASH, salt or _DUMMY_SALT)


def parse_base64_json(encoded: str, max_decoded_bytes: int) -> object:
    """Decode a base64 JSON payload without invoking object deserializers."""
    if not isinstance(encoded, str) or len(encoded) > max_decoded_bytes:
        raise SecurityValidationError("Payload exceeds maximum allowed size")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise SecurityValidationError("Invalid base64 encoding")
    if len(raw) > max_decoded_bytes:
        raise SecurityValidationError("Decoded payload exceeds maximum allowed size")
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SecurityValidationError("Payload must be UTF-8 encoded JSON")


def safe_export_path(directory: str, name: str, extension: str) -> str:
    """Build a path under directory using a sanitized filename and extension."""
    filename = secure_filename(name)
    ext = extension.lower().lstrip(".")
    if not filename or ext not in {"csv", "json", "txt"}:
        raise SecurityValidationError("Invalid export name or format")
    path = os.path.realpath(os.path.join(directory, f"{filename}.{ext}"))
    if not is_within_directory(directory, path):
        raise SecurityValidationError("Invalid export path")
    return path


def is_within_directory(directory: str, target: str) -> bool:
    """Return True when target resolves inside directory."""
    abs_dir = os.path.realpath(directory)
    abs_target = os.path.realpath(target)
    try:
        return os.path.commonpath([abs_dir, abs_target]) == abs_dir
    except ValueError:
        return False


def sanitize_header_value(value: str, default: str = "") -> str:
    """Remove characters that can break HTTP response headers."""
    cleaned = str(value or default).replace("\r", "").replace("\n", "").strip()
    return cleaned or default


def render_safe_format(template: str, values: dict, escape_values: bool = False) -> str:
    """Render a simple ``str.format`` template using only direct field names."""
    formatter = string.Formatter()
    for _, field_name, _, _ in formatter.parse(template):
        if not field_name:
            continue
        if not field_name.isidentifier() or field_name not in values:
            raise SecurityValidationError(f"Unsupported template field: {field_name}")

    rendered_values = {}
    for key, value in values.items():
        rendered_values[key] = str(escape(value)) if escape_values else value
    try:
        return template.format_map(rendered_values)
    except (KeyError, IndexError, ValueError) as exc:
        raise SecurityValidationError(f"Format error: {exc}")


_BINARY_OPERATORS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a**b if abs(b) <= 10 else (_raise("Exponent too large")),
}
_UNARY_OPERATORS = {
    ast.UAdd: lambda a: +a,
    ast.USub: lambda a: -a,
}
_SAFE_FUNCTIONS = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sum": sum,
    "len": len,
}


def _raise(message: str):
    raise SecurityValidationError(message)


def safe_eval_expression(expression: str, context: dict | None = None):
    """Evaluate a small expression language without Python builtins or attributes."""
    if not isinstance(expression, str) or len(expression) > 500:
        raise SecurityValidationError("Formula is required and must be under 500 characters")
    tree = ast.parse(expression, mode="eval")
    names = dict(_SAFE_FUNCTIONS)
    if context:
        names.update(context)

    def evaluate(node):
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str, bool)) or node.value is None:
                return node.value
            raise SecurityValidationError("Unsupported literal")
        if isinstance(node, ast.Name):
            if node.id not in names:
                raise SecurityValidationError(f"Unknown name: {node.id}")
            return names[node.id]
        if isinstance(node, ast.BinOp):
            op = _BINARY_OPERATORS.get(type(node.op))
            if op is None:
                raise SecurityValidationError("Unsupported operator")
            return op(evaluate(node.left), evaluate(node.right))
        if isinstance(node, ast.UnaryOp):
            op = _UNARY_OPERATORS.get(type(node.op))
            if op is None:
                raise SecurityValidationError("Unsupported unary operator")
            return op(evaluate(node.operand))
        if isinstance(node, ast.List):
            return [evaluate(element) for element in node.elts]
        if isinstance(node, ast.Tuple):
            return tuple(evaluate(element) for element in node.elts)
        if isinstance(node, ast.Dict):
            return {evaluate(key): evaluate(value) for key, value in zip(node.keys, node.values, strict=True)}
        if isinstance(node, ast.Subscript):
            value = evaluate(node.value)
            key = evaluate(node.slice)
            return value[key]
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCTIONS:
                raise SecurityValidationError("Function is not allowed")
            if node.keywords:
                raise SecurityValidationError("Keyword arguments are not allowed")
            return names[node.func.id](*(evaluate(arg) for arg in node.args))
        raise SecurityValidationError("Unsupported expression")

    result = evaluate(tree)
    if isinstance(result, (int, float)) and (not math.isfinite(result) or abs(result) > MAX_FORMULA_RESULT):
        raise SecurityValidationError("Formula result is outside the allowed range")
    return result


def safe_numeric_formula(expression: str):
    """Evaluate a numeric-only formula."""
    result = safe_eval_expression(expression)
    if not isinstance(result, (int, float)):
        raise SecurityValidationError("Formula must produce a number")
    return result


def validate_public_http_url(url: str):
    """Validate a URL before server-side HTTP access."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise SecurityValidationError("Only absolute http and https URLs are allowed")
    if parsed.username or parsed.password:
        raise SecurityValidationError("Credentials in URLs are not allowed")
    addresses = socket.getaddrinfo(parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    for family, _, _, _, sockaddr in addresses:
        ip = ipaddress.ip_address(sockaddr[0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise SecurityValidationError("URLs resolving to private/internal addresses are not allowed")
        if family not in {socket.AF_INET, socket.AF_INET6}:
            raise SecurityValidationError("Unsupported address family")
    return parsed


def rows_to_csv(rows: list[dict]) -> str:
    """Render dictionaries as CSV without shelling out."""
    if not rows:
        return ""
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()
