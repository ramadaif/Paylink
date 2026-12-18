from fastapi import FastAPI

from app.fees.router import router as fees_router

app = FastAPI(title="PayLink")


@app.get("/health")
def health():
    return {"status": "ok"}


app.include_router(fees_router)
