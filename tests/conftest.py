import os
import tempfile
from pathlib import Path

# Point the app at a throwaway SQLite file before any app module is imported.
_tmp = Path(tempfile.mkdtemp()) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp.as_posix()}"

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def client():
    from app.main import app

    with TestClient(app) as c:  # runs the lifespan, so the DB is seeded
        yield c
