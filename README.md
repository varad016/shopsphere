# ShopSphere

ShopSphere is a small microservices-based e-commerce platform built with Python (FastAPI, SQLAlchemy, Alembic), PostgreSQL, Redis, AWS SQS, plain HTML/CSS/JS, and Nginx.

## Repository Layout

```text
.
├── docs/
│   └── design.md                  # Architecture, API contracts, schemas, saga & failure paths
├── frontend/                      # Static HTML/CSS/JS storefront + Nginx reverse-proxy template
├── services/
│   ├── catalog/                   # Auth (JWT), products, Redis product cache & cart
│   ├── inventory/                 # Internal-only stock reservation and release
│   ├── order/                     # Checkout saga orchestration, simulated payment, SQS outbox
│   └── notification-worker/       # SQS consumer for order confirmation/failure notifications
├── .gitignore
├── README.md
└── RUNBOOK.md                     # Operational reference (ports, env vars, commands)
```

## Design & Architecture

See [docs/design.md](docs/design.md) for API contracts, database schemas, SQS message format, and the checkout saga including failure and recovery paths.


Terraform : for IaC

## Production Helm Chart Ownership

The authoritative production application Helm chart lives in the separate GitOps repository (`shopsphere-gitops/helm/shopsphere`). The copy under `helm/shopsphere/` in this repository is retained for reference and is intentionally not kept in sync with GitOps-only monitoring configurations (`ServiceMonitor`, named `http` Service ports, and `monitoring:` values).
