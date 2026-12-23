"""Test database setup.

Default: a throwaway SQLite file.
TEST_POSTGRES=1: the Postgres in .env, inside a temporary schema that is created here and dropped
at the end, so the real tables in `public` are never touched.
"""
import os
import secrets
import tempfile
from pathlib import Path

import pytest

_schema = None
_base_url = None

if os.getenv("TEST_POSTGRES") == "1":
    from dotenv import dotenv_values
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    _env = dotenv_values(Path(__file__).resolve().parent.parent / ".env")
    _base_url = make_url(_env["DATABASE_URL"]).set(drivername="postgresql+psycopg")
    _schema = "pytest_" + secrets.token_hex(4)
    _admin = create_engine(_base_url)
    with _admin.begin() as c:
        c.execute(text(f'CREATE SCHEMA "{_schema}"'))
    _admin.dispose()
    os.environ["DATABASE_URL"] = _base_url.update_query_dict(
        {"options": f"-csearch_path={_schema}"}
    ).render_as_string(hide_password=False)
else:
    _tmp = Path(tempfile.mkdtemp()) / "test.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{_tmp.as_posix()}"

from fastapi.testclient import TestClient  # noqa: E402  (after DATABASE_URL is set)


def pytest_sessionfinish(session, exitstatus):
    if not _schema:
        return
    from app.db import engine

    engine.dispose()
    admin = create_engine(_base_url)
    with admin.begin() as c:
        c.execute(text(f'DROP SCHEMA "{_schema}" CASCADE'))
    admin.dispose()


@pytest.fixture(scope="session")
def client():
    from app.db import engine
    from app.main import app

    if _schema:  # never run the suite against the real tables
        with engine.connect() as c:
            assert c.execute(text("select current_schema()")).scalar() == _schema
    with TestClient(app) as c:  # runs the lifespan, so the DB is seeded
        yield c
