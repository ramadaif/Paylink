# Deployment comparison: local Compose vs virtual machine vs managed container service

**Author:** Member 3

PayLink needs three processes: the FastAPI app (port 8000), PostgreSQL 16 and RabbitMQ.
Costs below are approximate USD for a small university project and are only for comparison.

| | Local Docker Compose (laptop) | Virtual machine (IaaS) | Managed container service (PaaS/CaaS) |
|---|---|---|---|
| What it is | All three containers on one laptop, started with `docker compose up -d --build` | One rented Linux VM (Azure, AWS, DigitalOcean); install Docker and run the same `docker-compose.yml` | Push the image to a platform (Azure Container Apps, AWS ECS Fargate, Render) that runs and scales it; Postgres and RabbitMQ as managed add-ons |
| Cost | Free (only the laptop and electricity) | About $5-20 per month for a small VM, plus backups and snapshot storage | About $15-50+ per month for always-on app compute, about $15+ for managed Postgres, and a separate managed RabbitMQ (e.g. CloudAMQP); scale-to-zero is cheaper but has cold starts |
| Scaling | None: one host, one replica. Bigger load means a bigger laptop. Deploys stop the stack briefly | Manual and vertical: resize the VM. Horizontal scaling means more VMs and moving Postgres and RabbitMQ out (they cannot simply be copied) | Automatic: add replicas behind a managed load balancer, rolling and zero-downtime deploys, managed HTTPS |
| Risk | Laptop sleeps or dies, port conflicts, data lives in a local Docker volume; a self-hosted CI runner on the laptop is a risk if the repo is public | You own OS patching, Docker updates, firewall, TLS certificates, backups and monitoring; one VM is a single point of failure | Vendor lock-in, config drift from Compose, per-service cost surprises; RabbitMQ is not a built-in managed product and needs its own broker; secrets must be managed |
| Fit for PayLink | Development, tests, the 8-minute demo video, and the target of our self-hosted GitHub Actions deploy job | A cheap always-on demo server for the team | The right choice if PayLink went into real production |

## What stays the same in all three

- The same Docker image is built once (`paylink-app`) and configured through environment
  variables (`DATABASE_URL`, `RABBITMQ_URL`), never hard-coded.
- Startup runs pending SQL migrations once (`app/migrate.py`) and the app exposes
  `GET /health` for the health check.
- Deploys keep the old image tagged `paylink-app:previous`, rebuild, then poll `/health`;
  if the check fails the script re-tags `previous` and restarts without rebuilding
  (`docs/rollback.md`, `scripts/deploy.ps1`).

## Decision for this project

We deploy locally with Docker Compose on the self-hosted runner because it costs nothing
and matches the demo setup. The manual script `scripts/deploy.ps1` repeats the same
tag/rebuild/health-check/rollback steps when the runner is unavailable. For a real
deployment we would move the app to a managed container service, use managed Postgres and
a managed RabbitMQ broker, and keep the VM only as a cheaper intermediate step.
