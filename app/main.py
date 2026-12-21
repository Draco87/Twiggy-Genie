"""Twiggy service: one FastAPI app for the API, /mcp, the agent and the web UI."""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from sqlalchemy.orm import Session

from app.db import engine, get_session
from app.seed import counts, init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()  # create tables and seed the catalogue if anything is missing
    yield


app = FastAPI(title="Twiggy", version="0.1.0", lifespan=lifespan)


@app.get("/health")
def health(session: Session = Depends(get_session)) -> dict:
    return {"status": "ok", "db": engine.dialect.name, **counts(session)}
