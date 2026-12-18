import logging
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.wallet_payments import router as wallet_payments_router
from app.billers import router as billers_router
from app.fees.router import router as fees_router
from app.payments import router as payments_router
from app.reconciliation import router as reconciliation_router
from app.billers.router import router as billers_router
from app.migrate import run_migrations
from app.notifications.broker import run_consumer
from app.notifications.dispatcher import events
from app.payments.router import router as payments_router
from app.reconciliation.router import router as reconciliation_router

logging.basicConfig(level=logging.INFO)

app.include_router(wallet_payments_router)
app.include_router(billers_router)
app.include_router(fees_router)
app.include_router(payments_router)
app.include_router(reconciliation_router)

@asynccontextmanager
async def lifespan(app: FastAPI):
    run_migrations(os.getenv("DATABASE_URL"))

    stop = threading.Event()
    rabbitmq_url = os.getenv("RABBITMQ_URL")

    if rabbitmq_url:
        consumer_thread = threading.Thread(
            target=run_consumer,
            args=(rabbitmq_url, events, stop),
            daemon=True,
        )
        consumer_thread.start()

    yield

    stop.set()


app = FastAPI(
    title="PayLink",
    lifespan=lifespan,
)


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(billers_router)
app.include_router(wallet_payments_router)
app.include_router(payments_router)
app.include_router(reconciliation_router)
