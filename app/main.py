"""Twiggy service: one FastAPI app for the API, /mcp, the agent and the web UI."""
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from starlette.routing import Route

from app.api import router as api_router
from app.chat_api import router as chat_router
from app.config import WEB_DIST
from app.db import engine, get_session
from app.errors import ServiceError
from app.mcp_server import McpEndpoint
from app.seed import counts, init_db


async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
    return JSONResponse(status_code=exc.status, content={"error": exc.to_dict()}, headers=headers)


HEALTH_DB_EVERY = 3600  # seconds
_health: dict = {}


def health(session: Session = Depends(get_session)) -> dict:
    """Render calls this every few seconds. Reading the database each time would never let Neon rest, and its free
    hours would run out in about 17 days, so the counts are reread at most once an hour."""
    if not _health or time.monotonic() - _health["at"] > HEALTH_DB_EVERY:
        _health.update(at=time.monotonic(), counts=counts(session))
    return {"status": "ok", "db": engine.dialect.name, **_health["counts"]}


def create_app() -> FastAPI:
    mcp = McpEndpoint()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db()  # create tables and seed the catalogue if anything is missing
        async with mcp.run():
            yield

    app = FastAPI(title="Twiggy", version="0.4.0", lifespan=lifespan)
    app.include_router(api_router)
    app.include_router(chat_router)
    app.router.routes += [Route("/mcp", endpoint=mcp), Route("/mcp/", endpoint=mcp)]
    app.add_exception_handler(ServiceError, service_error_handler)
    app.add_api_route("/health", health)
    if WEB_DIST.is_dir():  # last, so it only gets paths nothing else matched
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True))
    return app


app = create_app()
