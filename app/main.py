from fastapi import FastAPI

from app.api.wallet_payments import router as wallet_payments_router

app = FastAPI(title="PayLink")
app.include_router(wallet_payments_router)


@app.get("/health")
def health():
    return {"status": "ok"}