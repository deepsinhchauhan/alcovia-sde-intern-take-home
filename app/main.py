"""FastAPI application entry point for the Alcovia tool layer."""

from fastapi import FastAPI

app = FastAPI(title="Alcovia Tool Layer", version="0.1.0")


@app.get("/tools")
def list_tools() -> dict:
    return {"tools": []}
