"""Twiggy service: one FastAPI app for the API, /mcp, the agent and the web UI."""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api import router as api_router
from app.db import engine, get_session
from app.errors import ServiceError
from app.seed import counts, init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()  # create tables and seed the catalogue if anything is missing
    yield


app = FastAPI(title="Twiggy", version="0.2.0", lifespan=lifespan)
app.include_router(api_router)


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
    return JSONResponse(status_code=exc.status, content={"error": exc.to_dict()}, headers=headers)


@app.get("/health")
def health(session: Session = Depends(get_session)) -> dict:
    return {"status": "ok", "db": engine.dialect.name, **counts(session)}
