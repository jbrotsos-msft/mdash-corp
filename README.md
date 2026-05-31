# MDash Store API

Backend service for the MDash storefront. Provides product catalog,
order management, payments, account transfers, coupons, customer
feedback, file ingestion, and reporting endpoints used by the
storefront, internal dashboards, and partner integrations.

Built with Flask. Containerized with Docker. Runs on Azure App Service
for Containers (production) or AKS (alternative target). Manifests for
both deployment paths are included.

## Quick Start

The supported runtime is the container image. Build it once and run it
either with Docker Compose (recommended for local iteration) or with
`docker run`.

### Local (Docker Compose)

```bash
cp .env.example .env
docker compose up --build
```

Compose mounts the `.env` file, exposes the API on `http://localhost:8000`,
and enables the demo seed fixture (`MDASH_SEED_DEMO=1`) so the three
sample accounts are available for manual testing.

### Local (Docker)

```bash
docker build -t mdash-store .
docker run --rm -p 8000:8000 \
  -e JWT_SECRET=$(openssl rand -hex 32) \
  -e CORS_ALLOWED_ORIGINS=https://app.example.com \
  mdash-store
```

### Tests

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest
ruff check .
```

### Optional: Flask development server

For quick iteration on a single route, the Flask development server can
be invoked directly. **Do not use this server for anything other than
local development** — it is single-threaded, has no graceful shutdown,
and is not safe to expose on a network interface.

```bash
pip install -r requirements.txt
export FLASK_APP=app.py
flask run --host 127.0.0.1 --port 5000
```

## Architecture

```
app.py              Application factory, CORS, blueprint registration
wsgi.py             Gunicorn WSGI entry point (production)
models/
  database.py       In-memory data store with optional seed fixture
  auth.py           JWT authentication middleware
  order.py          Order model and reference generation
routes/
  auth.py           Login and token issuance
  users.py          User profile lookup
  products.py       Product catalog, webhooks, exports
  orders.py         Order creation, lookup, history
  payments.py       Checkout, refunds, balance
  transfers.py      Account-to-account balance transfers
  coupons.py        Discount coupon management
  feedback.py       Customer feedback and reviews
  search.py         Product search with card previews
  reports.py        Report generation and templates
  files.py          File upload, download, import, extract
  imports.py        Data import (XML, binary, expressions)
  public_api.py     Partner-facing utility endpoints
  admin.py          Admin role management workflow
tests/              Pytest smoke suite
infra/              Azure Bicep templates
k8s/                Kubernetes manifests (Deployment, Service, Ingress, HPA, PDB, NetworkPolicy)
.github/workflows/  CI (lint + test + build) and Deploy (Azure)
```

## Configuration

| Variable | Purpose | Default |
| --- | --- | --- |
| `JWT_SECRET` | HMAC signing key for JWT tokens. **Required.** | — (process exits at startup) |
| `MDASH_ALLOW_EPHEMERAL_JWT` | Set to `1` for local dev to fall back to a random per-process key. Do not use in production. | `0` |
| `CORS_ALLOWED_ORIGINS` | Comma-separated list of origins permitted for cross-origin requests. | empty (same-origin only) |
| `SERVER_NAME` | Flask `SERVER_NAME` for URL generation. | unset |
| `PORT` | Listen port for the container. | `8000` |
| `GUNICORN_WORKERS` | Number of gunicorn worker processes. | `4` |
| `GUNICORN_TIMEOUT` | Worker request timeout in seconds. | `30` |
| `LOG_LEVEL` | Root log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`). | `INFO` |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Enables Azure Monitor / Application Insights telemetry when `azure-monitor-opentelemetry` is installed. | unset |
| `MDASH_FEEDBACK_DB_PATH` | Filesystem path for the feedback SQLite database. | `${TMP}/mdash/feedback.db` |
| `MDASH_SEARCH_DB_PATH` | Filesystem path for the search SQLite database. | `${TMP}/mdash/search.db` |
| `MDASH_SEED_DEMO` | Set to `1` to populate sample accounts on boot. Leave unset in production. | `0` |
| `SEED_PASSWORD_ALICE`, `SEED_PASSWORD_BOB`, `SEED_PASSWORD_CAROL` | Seed account passwords used when the demo fixture runs. | random per process |

In Azure, `JWT_SECRET` is loaded from Key Vault via App Service's
`@Microsoft.KeyVault(...)` reference. In Kubernetes, source it from
Azure Key Vault via the Secrets Store CSI driver rather than committing
a `Secret` manifest.

## Observability

The application configures stdout logging in `create_app()` with a
request ID threaded through every response (`X-Request-ID` header).
When `APPLICATIONINSIGHTS_CONNECTION_STRING` is present at startup,
the app additionally calls `configure_azure_monitor()` from
`azure-monitor-opentelemetry` to export traces, metrics, and logs to
Application Insights. The package is an optional install; when absent
the wiring is skipped with a warning.

```bash
pip install azure-monitor-opentelemetry  # optional
```

## Authentication

Endpoints that mutate or expose customer data require a bearer JWT
issued by `POST /api/auth/login`. Admin-only endpoints additionally
require the `admin` role on the token. The product catalog, search,
feedback submission, and partner utility endpoints are public.

## Health

`GET /health` returns `{"status": "ok"}` and is wired to both the
container `HEALTHCHECK` and the App Service / Kubernetes probes.

## Deployment

- **Azure App Service for Containers** — see `infra/README.md`.
- **Kubernetes / AKS** — see `k8s/README.md`.
- **CI/CD** — `.github/workflows/ci.yml` lints, tests, and publishes
  the container image to GHCR on every push to `main`. The `Deploy`
  workflow runs on successful CI and uses OIDC federated credentials
  to push the new image to the App Service slot.

## License

Proprietary — MDash Platform, Inc. All rights reserved.
