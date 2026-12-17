from fastapi import FastAPI

from app.billers.router import router as billers_router
from app.payments.router import router as payments_router
from app.reconciliation.router import router as reconciliation_router

app = FastAPI(title="PayLink")


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(billers_router)
app.include_router(payments_router)
app.include_router(reconciliation_router)
