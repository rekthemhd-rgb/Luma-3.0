from __future__ import annotations

from fastapi import FastAPI

app = FastAPI(title="Jarvis Worker Health")


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict:
    return {"status": "ready"}

