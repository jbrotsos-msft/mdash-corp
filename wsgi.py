"""WSGI entry point for production deployment.

Usage:
    gunicorn wsgi:app --bind 0.0.0.0:8000 --workers 4

The demo seed fixture is opt-in: set MDASH_SEED_DEMO=1 to populate
the process-local user cache on startup. Production deployments backed
by a real identity store should leave this unset.
"""
import logging
import os

from app import app

__all__ = ["app"]

log = logging.getLogger(__name__)

if os.environ.get("MDASH_SEED_DEMO", "0") == "1":
    from models.database import seed_data
    seed_data()
    log.info("Demo seed data loaded (MDASH_SEED_DEMO=1)")
