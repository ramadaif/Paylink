import logging
import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.billers import router as billers_router
from app.payments import router as payments_router
from app.reconciliation import router as reconciliation_router

app = FastAPI(title="PayLink")


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(billers_router)
app.include_router(payments_router)
app.include_router(reconciliation_router)
