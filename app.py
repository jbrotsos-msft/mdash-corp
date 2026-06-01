"""E-Commerce REST API — serves product catalog, orders, payments, and integrations.

Deployed behind an Azure Application Gateway. Authentication is enforced
on customer, payment, transfer, and admin endpoints via JWT bearer tokens.
"""
import logging
import os
import sys
import uuid

from flask import Flask, jsonify, request

from routes.admin import admin_bp
from routes.auth import auth_bp
from routes.coupons import coupons_bp
from routes.feedback import feedback_bp
from routes.files import files_bp
from routes.imports import imports_bp
from routes.orders import orders_bp
from routes.payments import payments_bp
from routes.products import products_bp
from routes.public_api import public_api_bp
from routes.reports import reports_bp
from routes.search import search_bp
from routes.transfers import transfers_bp
from routes.users import users_bp

log = logging.getLogger(__name__)


def _configure_logging() -> None:
    """Configure root logging once per process.

    Honors LOG_LEVEL (default INFO). Logs go to stdout so the platform
    log shipper (App Service log stream, Kubernetes pod logs, etc.)
    captures them.
    """
    level_name = os.environ.get("LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)

    root = logging.getLogger()
    if root.handlers:
        return

    handler = logging.StreamHandler(stream=sys.stdout)
    handler.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s %(levelname)s %(name)s [%(request_id)s] %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S%z",
            defaults={"request_id": "-"},
        )
    )
    root.addHandler(handler)
    root.setLevel(level)


def _configure_observability(app: Flask) -> None:
    """Wire Azure Monitor / Application Insights when configured.

    The exporter is loaded lazily so the package is only required in
    environments that opt in via APPLICATIONINSIGHTS_CONNECTION_STRING.
    """
    if not os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING"):
        return
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor
    except ImportError:
        log.warning(
            "APPLICATIONINSIGHTS_CONNECTION_STRING is set but "
            "azure-monitor-opentelemetry is not installed; telemetry disabled."
        )
        return

    configure_azure_monitor(
        logger_name="mdash",
        instrumentation_options={
            "flask": {"enabled": True},
            "requests": {"enabled": True},
        },
    )
    log.info("Azure Monitor telemetry enabled.")


def _register_error_handlers(app: Flask) -> None:
    """Return JSON error bodies for the API surface."""

    @app.errorhandler(404)
    def not_found(_err):
        return jsonify({"error": "Not found"}), 404

    @app.errorhandler(405)
    def method_not_allowed(_err):
        return jsonify({"error": "Method not allowed"}), 405

    @app.errorhandler(500)
    def internal_error(err):
        rid = getattr(request, "request_id", "-")
        log.exception("Unhandled exception (request_id=%s): %s", rid, err)
        return jsonify({"error": "Internal server error", "request_id": rid}), 500


def create_app():
    app = Flask(__name__)
    # Bound the size of incoming request bodies so handlers that decode
    # base64 / binary payloads cannot be forced to allocate huge buffers.
    app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024
    _configure_logging()
    _configure_observability(app)
    _register_error_handlers(app)

    server_name = os.environ.get("SERVER_NAME")
    if server_name:
        app.config["SERVER_NAME"] = server_name

    app.register_blueprint(auth_bp, url_prefix="/api/auth")
    app.register_blueprint(users_bp, url_prefix="/api/users")
    app.register_blueprint(orders_bp, url_prefix="/api/orders")
    app.register_blueprint(admin_bp, url_prefix="/api/admin")
    app.register_blueprint(payments_bp, url_prefix="/api/payments")
    app.register_blueprint(products_bp, url_prefix="/api/products")
    app.register_blueprint(transfers_bp, url_prefix="/api/transfers")
    app.register_blueprint(coupons_bp, url_prefix="/api/coupons")
    app.register_blueprint(search_bp, url_prefix="/api/search")
    app.register_blueprint(files_bp, url_prefix="/api/files")
    app.register_blueprint(reports_bp, url_prefix="/api/reports")
    app.register_blueprint(imports_bp, url_prefix="/api/imports")
    app.register_blueprint(feedback_bp, url_prefix="/api/feedback")
    app.register_blueprint(public_api_bp, url_prefix="/api/public")

    @app.before_request
    def attach_request_id():
        request.request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex

    @app.after_request
    def add_response_headers(response):
        """Reflect Origin against the configured allowlist and surface
        the request ID for downstream correlation."""
        allowed_origins = os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",")
        allowed_origins = {o.strip() for o in allowed_origins if o.strip()}
        credentialed_origins = {
            o.strip()
            for o in os.environ.get("CORS_ALLOW_CREDENTIALS_ORIGINS", "").split(",")
            if o.strip()
        }
        origin = request.headers.get("Origin", "").strip()

        # Always advertise that the response varies based on Origin so caches
        # don't serve a wrong-origin response.
        existing_vary = response.headers.get("Vary", "")
        if "Origin" not in existing_vary:
            response.headers["Vary"] = (existing_vary + ", Origin").lstrip(", ")

        if origin and origin in allowed_origins:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, PATCH, DELETE, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
            # Only advertise credentialed access for origins that the
            # operator has explicitly opted in via a separate allowlist.
            if origin in credentialed_origins:
                response.headers["Access-Control-Allow-Credentials"] = "true"

        rid = getattr(request, "request_id", None)
        if rid:
            response.headers["X-Request-ID"] = rid
        return response

    @app.route("/health")
    def health():
        return {"status": "ok"}

    return app


app = create_app()
