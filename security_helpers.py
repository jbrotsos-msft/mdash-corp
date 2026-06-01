"""Shared input-safety helpers for API routes."""
import ast
import html
import ipaddress
import os
import socket
import string
from urllib.parse import urlparse

SAFE_ARITHMETIC_FUNCTIONS = {
    "abs": abs,
    "max": max,
    "min": min,
    "round": round,
    "sum": sum,
}


def is_within_directory(directory, target):
    """Return True if target resolves inside directory."""
    abs_dir = os.path.realpath(directory)
    abs_target = os.path.realpath(target)
    return abs_target == abs_dir or abs_target.startswith(abs_dir + os.sep)


def safe_header_value(value, default=""):
    """Strip characters that can create additional response headers."""
    cleaned = "".join(ch for ch in str(value or default) if ch not in "\r\n\"\\")
    return cleaned.strip() or default


def safe_template(template_text, context):
    """Render only ${identifier} placeholders with HTML-escaped values."""
    safe_context = {key: html.escape(str(value)) for key, value in context.items()}
    return string.Template(str(template_text)).safe_substitute(safe_context)


def validate_public_http_url(url):
    """Validate that a URL resolves only to public HTTP(S) addresses."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Only http and https URLs with hostnames are allowed")

    try:
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError("Could not resolve hostname") from exc

    for _family, _socktype, _proto, _canonname, sockaddr in addresses:
        host = sockaddr[0]
        try:
            ip = ipaddress.ip_address(host)
        except ValueError as exc:
            raise ValueError("Could not validate resolved address") from exc
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_reserved
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ValueError("URLs resolving to private/internal addresses are not allowed")
    return parsed


class _SafeExpressionEvaluator(ast.NodeVisitor):
    def __init__(self, names=None):
        self.names = names or {}

    def visit_Expression(self, node):
        return self.visit(node.body)

    def visit_Constant(self, node):
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("Only numeric constants are allowed")

    def visit_Name(self, node):
        if node.id in self.names:
            return self.names[node.id]
        raise ValueError(f"Unknown variable: {node.id}")

    def visit_List(self, node):
        return [self.visit(element) for element in node.elts]

    def visit_Tuple(self, node):
        return tuple(self.visit(element) for element in node.elts)

    def visit_UnaryOp(self, node):
        operand = self.visit(node.operand)
        if isinstance(node.op, ast.UAdd):
            return +operand
        if isinstance(node.op, ast.USub):
            return -operand
        raise ValueError("Unsupported unary operator")

    def visit_BinOp(self, node):
        left = self.visit(node.left)
        right = self.visit(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.FloorDiv):
            return left // right
        if isinstance(node.op, ast.Mod):
            return left % right
        if isinstance(node.op, ast.Pow):
            return left ** right
        raise ValueError("Unsupported binary operator")

    def visit_Call(self, node):
        if not isinstance(node.func, ast.Name) or node.func.id not in SAFE_ARITHMETIC_FUNCTIONS:
            raise ValueError("Unsupported function")
        args = [self.visit(arg) for arg in node.args]
        if node.keywords:
            raise ValueError("Keyword arguments are not allowed")
        return SAFE_ARITHMETIC_FUNCTIONS[node.func.id](*args)

    def generic_visit(self, node):
        raise ValueError(f"Unsupported expression element: {type(node).__name__}")


def safe_arithmetic(expression, names=None):
    """Evaluate a constrained arithmetic expression without Python eval."""
    tree = ast.parse(str(expression), mode="eval")
    return _SafeExpressionEvaluator(names).visit(tree)
