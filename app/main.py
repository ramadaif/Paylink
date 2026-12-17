import logging
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.migrate import run_migrations
from app.notifications.broker import run_consumer
from app.notifications.events import PaymentEvents
from app.notifications.service import NotificationService, PushProvider, SMSProvider

logging.basicConfig(level=logging.INFO)

events = PaymentEvents()
events.attach(NotificationService([SMSProvider(), PushProvider()]))


@asynccontextmanager
async def lifespan(app: FastAPI):
    run_migrations(os.getenv("DATABASE_URL"))
    stop = threading.Event()
    url = os.getenv("RABBITMQ_URL")
    if url:
        threading.Thread(
            target=run_consumer, args=(url, events, stop), daemon=True
        ).start()
    yield
    stop.set()


app = FastAPI(title="PayLink", lifespan=lifespan)


@app.get("/health")
def health():
    return {"status": "ok"}