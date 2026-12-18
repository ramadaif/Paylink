
from fastapi import FastAPI

from app.api.wallet_payments import router as wallet_payments_router
from app.billers import router as billers_router
from app.fees.router import router as fees_router
from app.payments import router as payments_router
from app.reconciliation import router as reconciliation_router

app = FastAPI(title="PayLink")

app.include_router(wallet_payments_router)
app.include_router(billers_router)
app.include_router(fees_router)
app.include_router(payments_router)
app.include_router(reconciliation_router)


@app.get("/health")
def health():
    return {"status": "ok"}
