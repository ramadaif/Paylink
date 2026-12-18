# PayLink

PayLink is a bill-payment and wallet backend: customers pay utility bills (electricity, water, mobile top-up, internet) from a digital wallet. This repository is the Year Work Project.

**Status:** Phase 2 (Member 2 - Billers and Reconciliation). Simple implementation.

## Tech stack

- Backend: Python, FastAPI
- Database: PostgreSQL 16 (docker-compose service)
- Containers: Docker and Docker Compose
- CI: GitHub Actions (lint with ruff, test with pytest)

## Run it

You need Docker Desktop installed and running.

```
git clone https://github.com/ramadaif/Paylink.git
cd Paylink
docker compose up --build
```

Then open http://localhost:8000/health. You should see:

```
{"status":"ok"}
```

Stop everything with `Ctrl+C`, then `docker compose down`.

## Run lint and tests without Docker

```
pip install -r requirements.txt
ruff check .
pytest
```

## Project structure

- `app/main.py` - FastAPI app and router wiring
- `app/billers/billers.py` - biller catalog + admin endpoints/store (US-06/US-07)
- `app/billers/adapters.py` - biller adapters + factory (ElectroCo, TopUpNet)
- `app/payments/payments.py` - payment flow, timeout/re-query, TopUpNet callback
- `app/reconciliation/reconciliation.py` - reconciliation and daily totals
- `mocks/electroco/main.py` - ElectroCo mock
- `mocks/topupnet/main.py` - TopUpNet mock
- `tests/` - pytest tests
- `docker-compose.yml` - local run (app + db + mocks)

## Member 2 notes (simple)

- Hard case 2: timeout -> `UNKNOWN`, money stays held, no auto-refund; retry schedule 1/5/15 min (max 3) + re-query endpoint.
- Hard case 6: duplicate TopUpNet callback is ignored/logged (no double state/money change).
- Hard case 7: settlement paid but PayLink failed/refunded is flagged; no automatic money/status change.
- Admin endpoints use `X-User-Role: admin` as a simple placeholder (real auth is the Accounts/Auth module).
- TopUpNet callback uses `X-Callback-Secret` as a simple shared-secret placeholder (real signature verification should replace it).
- Amount sent to the biller is the bill amount only; fee is PayLink revenue (kept in `total_amount`).
