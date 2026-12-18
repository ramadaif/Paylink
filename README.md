# PayLink

PayLink is a bill-payment and digital wallet backend developed as a Year Work Project. It allows customers to pay utility bills, including electricity, water, mobile top-ups, and internet services, using their digital wallet.

The system integrates with multiple biller providers, calculates service fees and agent commissions, processes payments, handles asynchronous payment updates, and supports payment reconciliation and notifications.
**Status:** Phase 2 (Mahmoud Elsonbaty  - Billers and Reconciliation). Simple implementation.

## Tech Stack

- **Backend:** Python, FastAPI
- **Database:** PostgreSQL 16
- **ORM / Database Access:** SQLAlchemy
- **Containers:** Docker and Docker Compose
- **Message Broker:** RabbitMQ
- **Testing:** Pytest and pytest-cov
- **Code Quality:** Ruff
- **CI/CD:** GitHub Actions

## Main Features

- **Wallet and Payments:** Payment creation, processing, status tracking, and refunds.
- **Biller Integrations:** Adapter-based integration with ElectroCo, AquaCo, and TopUpNet.
- **Service Fees:** Configurable fixed and percentage-based fees, promotional discounts, and agent commissions.
- **Notifications:** Payment notifications with retry handling.
- **Message Broker:** RabbitMQ-based payment event publishing and consumption.
- **Payment Reconciliation:** Compare PayLink payment records with biller settlement records and handle mismatches.
- **Admin Management:** Manage billers and application configuration.
- **Audit Logging:** Track administrative configuration changes.
- **Automated Testing:** Unit and integration tests for core backend functionality.

## Run the Project

Make sure Docker Desktop is installed and running.

```bash
git clone https://github.com/ramadaif/Paylink.git
cd Paylink
docker compose up --build
```

The API will be available at:

`http://localhost:8000`

Health check:

`http://localhost:8000/health`

Stop the containers with:

```bash
docker compose down
```

## Run Tests and Lint Locally

Install dependencies:

```bash
pip install -r requirements.txt
```

Run tests:

```bash
pytest
```

Run tests with coverage:

```bash
pytest --cov=app --cov-report=term-missing
```

Run lint:

```bash
ruff check .
```

## Project Structure

```text
app/
  billers/          Biller adapters, configuration, and integration logic
  fees/             Fee calculation and commission logic
  notifications/    Notification providers and retry handling
  payments/         Payment processing and status management
  reconciliation/   Settlement reconciliation and reporting
  main.py           FastAPI application entry point

tests/              Automated tests
docs/               Requirements and design documentation
.github/workflows/  GitHub Actions CI/CD workflows
Dockerfile          Application container image
docker-compose.yml  Application and database services
requirements.txt    Python dependencies
```

## Team Workflow

- `main` is protected, and all changes must go through a pull request.
- Every pull request must be reviewed by another teammate before merging.
- When AI generates more than half of a change, the AI tool must be acknowledged in the commit message.
- `app/main.py` - FastAPI app and router wiring
- `app/billers/billers.py` - biller catalog + admin endpoints/store (US-06/US-07)
- `app/billers/adapters.py` - biller adapters + factory (ElectroCo, TopUpNet)
- `app/payments/payments.py` - payment flow, timeout/re-query, TopUpNet callback
- `app/reconciliation/reconciliation.py` - reconciliation and daily totals
- `mocks/electroco/main.py` - ElectroCo mock
- `mocks/topupnet/main.py` - TopUpNet mock
- `tests/` - pytest tests
- `docker-compose.yml` - local run (app + db + mocks)

## Mahmoud Elsonbaty notes (simple)

- Hard case 2: timeout -> `UNKNOWN`, money stays held, no auto-refund; retry schedule 1/5/15 min (max 3) + re-query endpoint.
- Hard case 6: duplicate TopUpNet callback is ignored/logged (no double state/money change).
- Hard case 7: settlement paid but PayLink failed/refunded is flagged; no automatic money/status change.
- Admin endpoints use `X-User-Role: admin` as a simple placeholder (real auth is the Accounts/Auth module).
- TopUpNet callback uses `X-Callback-Secret` as a simple shared-secret placeholder (real signature verification should replace it).
- Amount sent to the biller is the bill amount only; fee is PayLink revenue (kept in `total_amount`).
