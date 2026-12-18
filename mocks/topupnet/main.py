from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="TopUpNet Mock")
PAYMENTS = {}

class PayIn(BaseModel):
    reference: str
    phone_number: str
    amount: str

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/payments")
def pay(payload: PayIn):
    # async biller: accept now, callback later
    if payload.reference in PAYMENTS:
        return PAYMENTS[payload.reference]
    result = {"status": "accepted", "provider_reference": f"TU-{payload.reference}"}
    PAYMENTS[payload.reference] = result
    return result

@app.get("/payments/{reference}")
def get_payment(reference: str):
    return PAYMENTS.get(reference, {"status": "not_found"})
